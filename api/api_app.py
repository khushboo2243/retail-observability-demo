from flask import Flask, jsonify, request, make_response 
import os, socket, time, random, sqlite3, json, logging, logging.config, sys, psutil, threading, uuid
from contextlib import closing
from opentelemetry import trace 
from opentelemetry.trace import SpanKind 
from datetime import datetime, timezone
from opentelemetry.trace import Status, StatusCode

from api_telemetry import annotate_response, current_trace_span_ids, bootstrap 

class OTelJSONFormatter(logging.Formatter):
    def format(self, record):
        # RFC3339-ish timestamp
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        ts = dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        payload = {
            "timestamp": ts,
            "level": record.levelname,
            "message": record.getMessage(),
            "service.name": os.getenv("OTEL_SERVICE_NAME"),
            "service.version": os.getenv("SERVICE_VERSION") or os.getenv("IMAGE_TAG"),
            "k8s.pod.name": os.getenv("POD_NAME"),
            "k8s.namespace.name": os.getenv("POD_NAMESPACE"),
            "traceId": getattr(record, "otelTraceID", None),
            "spanId": getattr(record, "otelSpanID", None),
            "logger": record.name,
            # Captures the stack trace if it exists
            "exception": self.formatException(record.exc_info) if record.exc_info else None,
            
        }
        
        return json.dumps({k: v for k, v in payload.items() if v is not None})

# Configure logging to use JSON formatter
logging.config.dictConfig({
    'version': 1,
    'formatters': {
        'otel_json': {
            '()': lambda: OTelJSONFormatter(),
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'stream': sys.stdout,
            'formatter': 'otel_json',
        },
    },
    'root': {
        'level': 'INFO',
        'handlers': ['console'],
    },
    'loggers': {
        'opentelemetry': {
            'level': 'WARNING',
            'handlers': ['console'],
            'propagate': False,
        },

    'werkzeug': {
        'level': 'INFO',
        'handlers': ['console'],
        'propagate': False,
    },
    'gunicorn.error': {
        'level': 'INFO',
        'handlers': ['console'],
        'propagate': False,
    },
    'gunicorn.access': {
        'level': 'INFO',
        'handlers': ['console'],
        'propagate': False,
    },
    },
})

app = Flask(__name__)
# programmatic instrumentation
bootstrap(app)


tracer = trace.get_tracer("retail-api")

DB_PATH = os.getenv("DB_PATH", "/tmp/app.db")

# --- SQLite helpers ----------------------------------------------------------
def get_conn():
    # Per-request connection; WAL for concurrent readers/writers.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # Setup commands: run on the connection itself, so they stay out of traces.
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn

def _create_tables():
    conn = get_conn()
    try:
        with conn:
            conn.execute("""
              CREATE TABLE IF NOT EXISTS inventory(
                sku TEXT PRIMARY KEY,
                qty INTEGER NOT NULL
              )""")
            conn.execute("""
              CREATE TABLE IF NOT EXISTS orders(
                id TEXT PRIMARY KEY,
                order_id TEXT,
                sku TEXT NOT NULL,
                qty INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at INTEGER NOT NULL
              )""")
            conn.execute("""
              CREATE TABLE IF NOT EXISTS payments(
                id TEXT PRIMARY KEY,
                order_id TEXT,
                amount REAL NOT NULL,
                created_at INTEGER NOT NULL
              )""")
            # Seed one SKU if missing
            conn.execute("INSERT OR IGNORE INTO inventory(sku,qty) VALUES(?,?)", ("demo-sku", 100))
    finally:
        conn.close()

def init_db():
    """
    Create the tables and the demo stock. Each Gunicorn worker does this when it starts,
    so two can reach a new database at the same moment. If it is busy, wait and try again.
    """
    for attempt in range(1, 11):
        try:
            _create_tables()
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or attempt == 10:
                raise
            time.sleep(0.2)

init_db()

def run_sql(conn, sql, params=()):
    """
    Run one statement so that it shows up in the trace. The SQLite instrumentation
    only records statements run through a cursor, not conn.execute().
    """
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur

def jitter(ms=50): time.sleep(random.uniform(0, ms/1000.0))

def _json(resp_obj, code=200):
    return annotate_response(make_response(jsonify(resp_obj), code))

# --- Memory failure demo -----------------------------------------------------
_memory_hog = bytearray()   # kept between requests, so the memory stays in use

def _rss_mib() -> int:
    """Memory this process is using right now, in MiB."""
    return int(psutil.Process().memory_info().rss / (1024 * 1024))

def _mem_pressure_allocate(target_mib: int):
    """Use more memory in 1 MiB steps, until this process reaches target_mib."""
    while _rss_mib() < target_mib:
        _memory_hog.extend(b"\0" * (1024 * 1024))

# --- Endpoints ---------------------------------------------------------------
@app.get("/healthz")
def health():
    mode = os.getenv("HERO_INCIDENT_MODE", "none").lower()
    only_probe = os.getenv("HERO_INCIDENT_ONLY_PROBE", "0") == "1"
    always = os.getenv("HERO_INCIDENT_ALWAYS", "0") == "1"
    sleep_s = float(os.getenv("HERO_INCIDENT_PROBE_SLEEP_S", "0") or 0)

    # Only apply to probe route if requested
    if only_probe and mode == "probe_slow" and always and sleep_s > 0:
        time.sleep(sleep_s)  # exceed probe timeout to trigger failure

    if only_probe and mode == "probe_fail" and always:
        return make_response({"ok": False, "error": "hero_probe_fail"}, 500)

    tid, sid = current_trace_span_ids()
    return _json({"ok": True, "host": socket.gethostname(), "trace_id": tid, "span_id": sid})

@app.get("/inventory/check")
def inventory_check():
    with tracer.start_as_current_span("inventory.verify_status") as span:
        sku = request.args.get("sku", "demo-sku") or ""
        t0 = time.time()

        # Anchor log: start
        #app.logger.info(f"inventory_check started sku={sku}")

        # Everything below is inside the try, so a staged failure is reported like a real one.
        try:
            # ---------------- HERO INCIDENT (safe) ----------------
            mode = os.getenv("HERO_INCIDENT_MODE", "none").lower()
            rate = float(os.getenv("HERO_INCIDENT_RATE", "0.0"))
            inject_latency_ms = int(os.getenv("HERO_INCIDENT_LATENCY_MS", "0") or 0)
            target_rss_mib = int(os.getenv("HERO_INCIDENT_TARGET_RSS_MIB", "0") or 0)
            fail_http = int(os.getenv("HERO_INCIDENT_FAIL_HTTP", "503") or 503)

            # Memory leak: every stock check keeps a bit more memory and never gives
            # it back. Orders keep working until the container runs out.
            if mode == "mem_leak":
                _memory_hog.extend(b"\1" * (int(os.getenv("HERO_INCIDENT_LEAK_MIB", "40")) * 1024 * 1024))
                span.set_attribute("demo.hero_mode", "mem_leak")
                span.set_attribute("demo.process_rss_mib", _rss_mib())

            injected = False
            if mode == "mem_pressure" and random.random() < rate:
                injected = True

                # Add span attributes so you can filter and screenshot in APM UI
                span.set_attribute("demo.hero_incident", True)
                span.set_attribute("demo.hero_mode", "mem_pressure")
                span.set_attribute("demo.injected_latency_ms", inject_latency_ms)
                span.set_attribute("demo.target_rss_mib", target_rss_mib)
                span.set_attribute("demo.fail_http", fail_http)

                # Apply memory pressure up to target (below container limit!)
                if target_rss_mib > 0:
                    _mem_pressure_allocate(target_rss_mib)

                if inject_latency_ms > 0:
                    time.sleep(inject_latency_ms / 1000.0)

                rss_mib = _rss_mib()
                app.logger.warning(
                    f"inventory_check degraded hero=mem_pressure rss_mib={rss_mib} "
                    f"target_rss_mib={target_rss_mib} latency_ms={inject_latency_ms}"
                )
                # Raise an exception to make the Span "Red" and provide a stack trace
                error_msg = f"Resource Exhaustion: RSS {rss_mib}MB exceeds safety threshold"
                raise MemoryError(error_msg)
                #return _json({"ok": False, "error": "hero_incident_mem_pressure", "rss_mib": rss_mib}, fail_http)
            
            # ------------------------------------------------------

            conn = get_conn()
            sql = "SELECT qty FROM inventory WHERE sku=?"

            #Using Sqlite3 instrumentation to get db spans
            row = run_sql(conn, sql, (sku,)).fetchone()

            qty = int(row["qty"]) if row else 0

            # Keep attribute names consistent (don’t mix qty vs quantity)
            span.set_attribute("retail.sku", sku)
            span.set_attribute("retail.quantity", qty)

            
            latency_ms = int((time.time() - t0) * 1000)
            #app.logger.info(f"inventory_check completed status=200 latency_ms={latency_ms}")

            return _json({"ok": True, "sku": sku, "available": qty > 0, "qty": qty})
        
        except Exception as e:
            # 2. THE CRITICAL STEP: Record the error in the Trace
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, str(e)))
            
            # 3. Log the exception so the stack trace appears in Log Analytics
            app.logger.exception(f"inventory_check failed: {type(e).__name__}")
            
            # 4. Return the correct HTTP status (503 for memory, 500 for others)
            code = 503 if isinstance(e, MemoryError) else 500
            return _json({"ok": False, "error": str(e)}, code)
        
@app.get("/order/create")
def order_create():
    with tracer.start_as_current_span("order.create") as span:
        jitter()

        sku = request.args.get("sku", "demo-sku")
        try:
            qty = int(request.args.get("qty", "1"))
        except ValueError:
            qty = 0
        if qty < 1:  # a negative quantity would add stock
            return _json({"ok": False, "error": "qty must be a whole number, 1 or more"}, 400)
        now = int(time.time())
        # Unique, so confirm and cancel can only ever touch this one order.
        order_id = f"ORD-{now}-{uuid.uuid4().hex[:6]}"

        span.set_attribute("retail.sku", sku)
        span.set_attribute("retail.quantity", qty)
        span.set_attribute("retail.order_id", order_id)

        conn = get_conn()
        try:
            with conn:
                # 1) Read current qty
                sql_select = "SELECT qty FROM inventory WHERE sku=?"
                row = run_sql(conn, sql_select, (sku,)).fetchone()
                current = int(row["qty"]) if row else 0
                span.set_attribute("retail.inventory_before", current)

                if current < qty:
                    span.set_attribute("retail.outcome", "insufficient_stock")
                    span.set_status(Status(StatusCode.ERROR, "insufficient_stock"))
                    return _json(
                        {"ok": False, "error": "insufficient_stock", "sku": sku, "qty": current},
                        409,
                    )

                # 2) Take the stock, only if enough is still there. Another order may
                # have taken it since the read above, so the database checks again
                # in the same step as the update.
                sql_update = "UPDATE inventory SET qty=qty-? WHERE sku=? AND qty>=?"
                if run_sql(conn, sql_update, (qty, sku, qty)).rowcount == 0:
                    span.set_attribute("retail.outcome", "insufficient_stock")
                    span.set_status(Status(StatusCode.ERROR, "insufficient_stock"))
                    return _json({"ok": False, "error": "insufficient_stock", "sku": sku}, 409)

                # 3) Insert order row
                sql_insert = """
                    INSERT INTO orders (order_id, sku, qty, status, created_at)
                    VALUES (?, ?, ?, ?, ?)
                """
                run_sql(conn, sql_insert, (order_id, sku, qty, "PENDING", now))

            span.set_attribute("retail.outcome", "pending")
            app.logger.info(f"order created order_id={order_id} sku={sku} qty={qty}")
            return _json({"ok": True, "order_id": order_id, "sku": sku, "qty": qty, "status": "PENDING"})

        except Exception as e:
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, str(e)))
            app.logger.exception("order_create failed")
            # Return JSON instead of raising to ensure trace headers are sent
            return _json({"ok": False, "error": str(e)}, 500)

        finally:
            conn.close()

def _close_order(order_id: str, new_status: str, span):
    """
    Move a PENDING order to PAID or CANCELLED. Cancelling also returns the stock.
    Only a PENDING order can change, so repeating a call never returns stock twice.
    """
    span.set_attribute("retail.order_id", order_id)
    conn = get_conn()
    try:
        with conn:
            changed = run_sql(conn, "UPDATE orders SET status=? WHERE order_id=? AND status='PENDING'",
                (new_status, order_id),
            ).rowcount
            if changed and new_status == "CANCELLED":
                row = run_sql(conn, "SELECT sku, qty FROM orders WHERE order_id=?", (order_id,)).fetchone()
                run_sql(conn, "UPDATE inventory SET qty=qty+? WHERE sku=?", (row["qty"], row["sku"]))

        if not changed:
            span.set_attribute("retail.outcome", "no_pending_order")
            span.set_status(Status(StatusCode.ERROR, "no_pending_order"))
            return _json({"ok": False, "error": "no_pending_order", "order_id": order_id}, 409)

        span.set_attribute("retail.outcome", new_status.lower())
        app.logger.info(f"order {new_status.lower()} order_id={order_id}")
        return _json({"ok": True, "order_id": order_id, "status": new_status})

    except Exception as e:
        span.record_exception(e)
        span.set_status(Status(StatusCode.ERROR, str(e)))
        app.logger.exception(f"order status change to {new_status} failed")
        return _json({"ok": False, "error": str(e)}, 500)

    finally:
        conn.close()

@app.get("/order/confirm")
def order_confirm():
    with tracer.start_as_current_span("order.confirm") as span:
        return _close_order(request.args.get("order_id", ""), "PAID", span)

@app.get("/order/cancel")
def order_cancel():
    with tracer.start_as_current_span("order.cancel") as span:
        return _close_order(request.args.get("order_id", ""), "CANCELLED", span)

def _is_bad_pod() -> bool:
    """
    # If set, treat ALL pods as "bad" (i.e., eligible for regression injection)
    """
    if os.getenv("PAYMENT_REGRESSION_ALL_PODS", "0") == "1":
        return True
    
    pod = os.getenv("POD_NAME", "")
    if not pod:
        return False
    return (sum(ord(c) for c in pod) % 2) == 1


def _hold_sqlite_write_lock(hold_ms: int, acquired_evt: threading.Event):
    """
    Acquire an EXCLUSIVE transaction and hold it for hold_ms.
    Signal acquired_evt once the lock is actually held.
    """
    conn2 = None
    try:
        # Use a real timeout so we reliably acquire the lock
        conn2 = sqlite3.connect(DB_PATH, timeout=3.0, check_same_thread=False)
        # Setup commands: run on the connection itself, so they stay out of traces.
        conn2.execute("PRAGMA journal_mode=WAL;")
        conn2.execute("PRAGMA synchronous=NORMAL;")

        # Acquire lock
        conn2.execute("BEGIN EXCLUSIVE;")
        acquired_evt.set()  # ✅ signal: lock is held

        time.sleep(max(0, hold_ms) / 1000.0)
        conn2.commit()
    except Exception:
        # If we fail, do NOT block the request forever
        acquired_evt.set()
    finally:
        try:
            if conn2:
                conn2.close()
        except Exception:
            pass


def _choose_tx_id() -> str:
    id_mode = os.getenv("PAYMENT_ID_MODE", "uuid").lower()
    bucket_ms = int(os.getenv("PAYMENT_COLLISION_BUCKET_MS", "1") or 1)
    collision_rate = float(os.getenv("PAYMENT_COLLISION_RATE", "1.0") or 1.0)

    if id_mode == "collide" and random.random() < collision_rate:
        # time-bucketed id => collisions under concurrency / fast repeats
        t_bucket = int(time.time() * 1000) // max(bucket_ms, 1)
        return f"TX-{t_bucket}"

    # default: safe id
    return f"TX-{uuid.uuid4().hex}"

@app.get("/payment/charge")
def payment_charge():
    with tracer.start_as_current_span("payment.charge") as span:
        jitter()

        # --- deployment-induced regression controls ---
        mode = os.getenv("PAYMENT_REGRESSION_MODE", "off").lower()
        rate = float(os.getenv("PAYMENT_REGRESSION_RATE", "0.0") or 0.0)
        hold_ms = int(os.getenv("PAYMENT_REGRESSION_HOLD_MS", "0") or 0)

        bad_pod = _is_bad_pod()
        inject = (mode == "sqlite_lock" and bad_pod and hold_ms > 0 and random.random() < rate)

        # Make it easy to filter in tracing UI
        #span.set_attribute("demo.regression.mode", mode)
        #span.set_attribute("demo.regression.bad_pod", bad_pod)
        #if inject:
         #   span.set_attribute("demo.regression.injected", True)
          #  span.set_attribute("demo.regression.hold_ms", hold_ms)

        tx_id = _choose_tx_id()
        #span.set_attribute("demo.payment_id_mode", os.getenv("PAYMENT_ID_MODE", "uuid"))

       # if os.getenv("PAYMENT_ID_MODE", "uuid").lower() == "collide":
        #    span.set_attribute("demo.collision_bucket_ms", int(os.getenv("PAYMENT_COLLISION_BUCKET_MS", "1") or 1))

        amount = float(request.args.get("amount", "19.99"))
        order_id = request.args.get("order_id")  # optional in legacy flow

        span.set_attribute("retail.amount", amount)
        if order_id:
            span.set_attribute("retail.order_id", order_id)

        # If injecting, start a background lock-holder just ahead of the write.
        # This makes the DB insert wait (looks like real contention) without breaking spans.
        if inject:
            acquired = threading.Event()
            threading.Thread(
                target=_hold_sqlite_write_lock,
                args=(hold_ms, acquired),
                daemon=True
            ).start()

            # Wait until the lock is confirmed held (or fails fast)
            acquired.wait(timeout=0.5)

            app.logger.warning(
            f"payment_charge regression injected mode=sqlite_lock hold_ms={hold_ms} "
            f"pod={os.getenv('POD_NAME')} version={os.getenv('SERVICE_VERSION')}"
            )

        # Staged failure: answer so late that the caller stops waiting.
        # The charge below is still saved, so the customer may have paid for a cancelled order.
        delay_ms = int(os.getenv("PAYMENT_DELAY_MS", "0") or 0)
        if delay_ms > 0:
            app.logger.warning(f"payment_charge delayed delay_ms={delay_ms}")
            time.sleep(delay_ms / 1000.0)

        # Use a slightly larger SQLite timeout so the request waits instead of failing.
        conn = sqlite3.connect(DB_PATH, timeout=3.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            # Setup commands: run on the connection itself, so they stay out of traces.
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")

            with conn:
                # Read the clock here, after any delay: when the payment was recorded.
                now = int(time.time())
                sql = "INSERT INTO payments(id,order_id,amount,created_at) VALUES (?,?,?,?)"
                run_sql(conn, sql, (tx_id, order_id, amount, now))

            app.logger.info(f"payment taken order_id={order_id} amount={amount}")
            return _json({"ok": True, "tx_id": tx_id, "order_id": order_id, "amount": amount})

        except Exception as e:
            # Keep traces intact: record + return JSON
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, str(e)))
            app.logger.exception(f"payment_charge failed: {type(e).__name__}")
            return _json({"ok": False, "error": str(e)}, 500)

        finally:
            conn.close()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
