"""SessionManager: registration, lookup, command queue, liveness."""
import threading
import time

from c2.server.sessions import SessionManager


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
