"""SessionManager: registration, lookup, command queue, liveness."""
import threading
import time

from c2.server.sessions import DEFAULT_PRUNE_SECONDS, SessionManager


class TestRegistration:
    def test_new_client_gets_sequential_ids(self):
        mgr = SessionManager()
        assert mgr.register_client("a@h@1") == 1
        assert mgr.register_client("b@h@2") == 2
        assert mgr.pwned_id == 2

    def test_same_client_keeps_its_id(self):
        mgr = SessionManager()
        first = mgr.register_client("a@h@1")
        second = mgr.register_client("a@h@1")
        assert first == second
        assert len(mgr.sessions) == 1

    def test_active_session_labels_update_on_register(self):
        mgr = SessionManager()
        mgr.register_client("ubuntu@box@1")
        assert mgr.client_account == "ubuntu"
        assert mgr.client_hostname == "box"

    def test_labels_ignore_non_active_session(self):
        mgr = SessionManager()
        mgr.register_client("first@box@1")
        mgr.register_client("second@other@2")
        # session 1 is active, so the second registration must not overwrite labels
        assert mgr.client_account == "first"

    def test_malformed_client_string_does_not_raise(self):
        mgr = SessionManager()
        mgr.register_client("nohostname")
        assert mgr.get_client_parts(1) == ("nohostname", "")


class TestClientParts:
    def test_splits_account_and_host(self):
        mgr = SessionManager()
        mgr.register_client("user@host@123")
        assert mgr.get_client_parts(1) == ("user", "host")

    def test_unknown_session_returns_empty(self):
        assert SessionManager().get_client_parts(99) == ("", "")


class TestCommandQueue:
    def test_queue_then_dequeue(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.queue_command("whoami")
        assert mgr.dequeue_command() == "whoami"

    def test_dequeue_on_empty_returns_none(self):
        assert SessionManager().dequeue_command() is None

    def test_has_pending(self):
        mgr = SessionManager()
        assert not mgr.has_pending()
        mgr.queue_command("x")
        assert mgr.has_pending()
        mgr.dequeue_command()
        assert not mgr.has_pending()

    def test_commands_queue_in_order(self):
        """A real FIFO queue: earlier commands are not dropped.

        Regression guard for the defect where queue_command() assigned
        pending_commands[sid] = command, silently replacing unserviced work.
        """
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        assert mgr.queue_command("cmd_one") == 1
        assert mgr.queue_command("cmd_two") == 2
        assert mgr.pending_count() == 2
        assert mgr.dequeue_command() == "cmd_one"
        assert mgr.dequeue_command() == "cmd_two"
        assert mgr.dequeue_command() is None
        assert mgr.pending_commands == {}

    def test_queue_is_cleared_for_a_session_once_drained(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.queue_command("only")
        mgr.dequeue_command()
        # The empty list is dropped so has_pending() stays cheap and honest.
        assert 1 not in mgr.pending_commands
        assert not mgr.has_pending()

    def test_queues_are_per_session(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        mgr.queue_command("for-one", session_id=1)
        mgr.queue_command("for-two", session_id=2)
        assert mgr.dequeue_command(session_id=1) == "for-one"
        assert mgr.dequeue_command(session_id=2) == "for-two"


class TestLiveness:
    def test_seconds_since_seen_is_recent(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        age = mgr.seconds_since_seen(1)
        assert age is not None and age < 1.0

    def test_unknown_session_has_no_timestamp(self):
        assert SessionManager().seconds_since_seen(42) is None

    def test_repeat_beacon_refreshes_timestamp(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        time.sleep(0.05)
        mgr.register_client("a@h@1")
        assert mgr.seconds_since_seen(1) < 0.05


class TestKillSession:
    def test_kill_drops_session_and_its_queue(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.queue_command("whoami")
        assert mgr.kill_session(1) is True
        assert mgr.sessions == {}
        assert mgr.last_seen == {}
        assert mgr.pending_commands == {}

    def test_kill_unknown_session_reports_failure(self):
        assert SessionManager().kill_session(99) is False

    def test_kill_active_session_falls_back_to_the_newest_live_one(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        mgr.register_client("c@h@3")
        mgr.active_session_id = 2
        mgr.kill_session(2)
        assert mgr.active_session_id == 3
        assert mgr.client_account == "c"

    def test_kill_last_session_resets_to_the_no_session_sentinel(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.kill_session(1)
        assert mgr.active_session_id == 1
        assert mgr.client_account == ""
        assert mgr.client_hostname == ""

    def test_killing_a_non_active_session_leaves_the_selection_alone(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        mgr.kill_session(1)
        assert mgr.active_session_id == 2

    def test_kill_is_recorded_as_an_event(self):
        from c2.logging.activity_log import ActivityLog
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmp:
            log = ActivityLog(os.path.join(tmp, "a.db"))
            mgr = SessionManager(activity_log=log)
            mgr.register_client("a@h@1")
            mgr.kill_session(1, reason="operator kill")
            kinds = [e["event_type"] for e in log.get_events()]
            assert "session_killed" in kinds
            detail = [e["detail"] for e in log.get_events() if e["event_type"] == "session_killed"][0]
            assert "operator kill" in detail


class TestPrune:
    def _aged(self, mgr, session_id, seconds):
        mgr.last_seen[session_id] = time.monotonic() - seconds

    def test_prune_drops_only_sessions_past_the_threshold(self):
        mgr = SessionManager()
        mgr.register_client("old@h@1")
        mgr.register_client("fresh@h@2")
        self._aged(mgr, 1, 600)
        removed = mgr.prune(300)
        assert [sid for sid, _, _ in removed] == [1]
        assert list(mgr.sessions) == [2]

    def test_prune_reports_the_age_it_removed(self):
        mgr = SessionManager()
        mgr.register_client("old@h@1")
        self._aged(mgr, 1, 400)
        (_, client, age), = mgr.prune(300)
        assert client == "old@h@1"
        assert 399 < age < 402

    def test_prune_keeps_sessions_at_the_threshold(self):
        mgr = SessionManager()
        mgr.register_client("edge@h@1")
        self._aged(mgr, 1, 100)
        assert mgr.prune(300) == []
        assert list(mgr.sessions) == [1]

    def test_no_timestamp_is_kept_rather_than_assumed_dead(self):
        """A session with no beacon timestamp cannot be proven quiet, so it stays.

        Dropping it would be a guess, and the guess that costs the most is
        removing a live implant. `kill <id>` is the explicit way out.
        """
        mgr = SessionManager()
        mgr.register_client("ghost@h@1")
        mgr.last_seen.pop(1)
        assert mgr.prune(300) == []
        assert list(mgr.sessions) == [1]

    def test_prune_clears_queued_commands_for_what_it_drops(self):
        mgr = SessionManager()
        mgr.register_client("old@h@1")
        mgr.queue_command("never-delivered")
        self._aged(mgr, 1, 600)
        mgr.prune(300)
        assert mgr.pending_commands == {}

    def test_prune_active_session_selects_another_live_one(self):
        mgr = SessionManager()
        mgr.register_client("old@h@1")
        mgr.register_client("live@h@2")
        self._aged(mgr, 1, 600)
        mgr.prune(300)
        assert mgr.active_session_id == 2

    def test_prune_with_nothing_old_is_a_no_op(self):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        assert mgr.prune(DEFAULT_PRUNE_SECONDS) == []
        assert list(mgr.sessions) == [1]

    def test_prune_logs_an_event_per_removed_session(self):
        from c2.logging.activity_log import ActivityLog
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmp:
            log = ActivityLog(os.path.join(tmp, "a.db"))
            mgr = SessionManager(activity_log=log)
            mgr.register_client("old@h@1")
            self._aged(mgr, 1, 600)
            mgr.prune(300)
            assert "session_pruned" in [e["event_type"] for e in log.get_events()]


class TestAutoSwitch:
    def test_off_by_default_keeps_the_first_session_active(self):
        mgr = SessionManager()
        mgr.register_client("first@h@1")
        mgr.register_client("second@h@2")
        assert mgr.active_session_id == 1
        assert mgr.take_auto_switch() is None

    def test_enabled_switches_when_the_active_session_is_quiet(self):
        mgr = SessionManager(auto_switch_on_new_session=True, auto_switch_quiet_seconds=60)
        mgr.register_client("first@h@1")
        mgr.last_seen[1] = time.monotonic() - 600
        mgr.register_client("second@h@2")
        assert mgr.active_session_id == 2
        assert mgr.take_auto_switch() == (1, 2)

    def test_enabled_does_not_switch_while_the_active_session_is_live(self):
        mgr = SessionManager(auto_switch_on_new_session=True, auto_switch_quiet_seconds=60)
        mgr.register_client("first@h@1")
        mgr.register_client("second@h@2")
        assert mgr.active_session_id == 1
        assert mgr.take_auto_switch() is None

    def test_auto_switch_is_announced_only_once(self):
        mgr = SessionManager(auto_switch_on_new_session=True, auto_switch_quiet_seconds=0)
        mgr.register_client("first@h@1")
        mgr.last_seen[1] = time.monotonic() - 1
        mgr.register_client("second@h@2")
        assert mgr.take_auto_switch() == (1, 2)
        assert mgr.take_auto_switch() is None

    def test_auto_switch_records_an_event(self):
        from c2.logging.activity_log import ActivityLog
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmp:
            log = ActivityLog(os.path.join(tmp, "a.db"))
            mgr = SessionManager(
                activity_log=log,
                auto_switch_on_new_session=True,
                auto_switch_quiet_seconds=0,
            )
            mgr.register_client("first@h@1")
            mgr.last_seen[1] = time.monotonic() - 1
            mgr.register_client("second@h@2")
            assert "session_auto_switch" in [e["event_type"] for e in log.get_events()]

    def test_a_never_seen_session_is_quiet_enough_to_replace(self):
        mgr = SessionManager(auto_switch_on_new_session=True, auto_switch_quiet_seconds=60)
        mgr.register_client("first@h@1")
        mgr.last_seen.pop(1)
        mgr.register_client("second@h@2")
        assert mgr.active_session_id == 2

    def test_no_implant_is_left_addressed_after_a_restart_chain(self):
        """A fresh server must address the only implant there is (#40).

        Without this the pointer stays at the id-1 sentinel and the first
        command an operator types is queued for a session that does not exist.
        """
        mgr = SessionManager()
        for epoch in (1, 2, 3):
            mgr.register_client(f"only@h@{epoch}")
            mgr.kill_session(mgr.active_session_id)
        mgr.register_client("only@h@4")
        assert mgr.active_session_id == mgr.pwned_id
        mgr.queue_command("whoami")
        assert mgr.dequeue_command() == "whoami"

    def test_new_implant_is_adopted_after_the_last_session_was_dropped(self):
        mgr = SessionManager()
        mgr.register_client("gone@h@1")
        mgr.kill_session(1)
        new_id = mgr.register_client("next@h@7")
        assert mgr.active_session_id == new_id
        assert mgr.take_auto_switch() is None


class TestConcurrency:
    def test_register_is_thread_safe(self):
        mgr = SessionManager()
        errors = []

        def worker(n):
            try:
                for i in range(50):
                    mgr.register_client(f"user{n}@host@1")
            except Exception as exc:  # pragma: no cover - only on a real race
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert len(mgr.sessions) == 8
