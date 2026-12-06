"""Order heartbeat daemon (BUILD_SPEC E4) on polymarket-client 0.21.0.

send_order_heartbeat() is opt-in dead-man's-switch: the FIRST accepted
heartbeat arms it, and from then on the exchange cancels ALL of this API
key's open orders if no heartbeat arrives for ~10s. There is no disarm -
stopping this daemon means every resting order is cancelled ~10s later.
That is the intended failure mode: a dead bot must not leave quotes
resting. Start it only from LiveExecutor.execute (first real order), never in
the constructor, paper or tests.

The switch belongs to the API key, not the process. Orders placed on the
same derived key by another process (scripts/step2_acceptance.py, a manual
order) die when this daemon stops, and two engines on one key fight over
the heartbeat id. Run one live engine per key.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

INTERVAL_S = 2.5
STALE_S = 6.0  # exchange cancels at ~10s without an accepted beat


class HeartbeatDaemon:
    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._heartbeat_id: str = ""  # empty string on first send (E4)
        self.last_ok_ts: float | None = None
        self.consecutive_failures = 0

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._beat()  # arm synchronously so healthy() is true before the first order
        self._thread = threading.Thread(target=self._run, name="clob-heartbeat", daemon=True)
        self._thread.start()
        log.info("Heartbeat daemon started (every %.1fs)", INTERVAL_S)

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        log.info("Heartbeat daemon stopped")

    def healthy(self) -> bool:
        return self.last_ok_ts is not None and time.time() - self.last_ok_ts < STALE_S

    def _send(self):
        from api.services.clob import get_clob_client
        resp = get_clob_client().send_order_heartbeat(heartbeat_id=self._heartbeat_id)
        self._heartbeat_id = resp.heartbeat_id
        self.last_ok_ts = time.time()
        self.consecutive_failures = 0

    def _beat(self):
        try:
            from polymarket.errors import OrderHeartbeatMismatchError
            try:
                self._send()
            except OrderHeartbeatMismatchError as e:
                # stale id (restart): adopt the server's id and retry now, a
                # rejected beat does not refresh the ~10s deadline
                self._heartbeat_id = e.heartbeat_id
                self._send()
        except Exception as e:
            self.consecutive_failures += 1
            log.warning("order heartbeat failed (%d in a row): %s",
                        self.consecutive_failures, e)

    def _run(self):
        while not self._stop.wait(INTERVAL_S):
            self._beat()


heartbeat_daemon = HeartbeatDaemon()
