# app.py — retail-web
from flask import Flask, jsonify, make_response
import os, socket, requests, time, logging, logging.config, sys,json
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from web_telemetry import bootstrap, current_trace_span_ids, annotate_response
from datetime import datetime, timezone


class OTelJSONFormatter(logging.Formatter):
    def format(self, record):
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
            #Captures stack trace for network/logic errors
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
bootstrap(app) 

tracer = trace.get_tracer(__name__)         # scope = module; service.name is set in bootstrap

# ---------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------
API_BASE = os.getenv("API_BASE", "http://api.demo-obs.svc.cluster.local:8080")



# ---------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------
BASE_CSS = """
<style>
  :root { --bg:#0f172a; --card:#111827; --txt:#e5e7eb; --muted:#9ca3af; --brand:#22c55e }
  *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--txt);font:16px/1.45 system-ui}
  .wrap{max-width:860px;margin:40px auto;padding:0 20px}
  .card{background:var(--card);border:1px solid #1f2937;border-radius:16px;box-shadow:0 6px 20px rgba(0,0,0,.25);padding:24px}
  .row{display:flex;gap:14px;flex-wrap:wrap}
  .btn{border:0;border-radius:12px;padding:12px 16px;background:var(--brand);color:#052e16;font-weight:700;cursor:pointer}
  .btn:disabled{opacity:.5;cursor:not-allowed}
  .muted{color:var(--muted)}
  .pill{display:inline-block;border-radius:999px;padding:4px 10px;background:#10b981;color:#052e16;font-weight:700}
  pre{white-space:pre-wrap;background:#0b1020;border-radius:12px;padding:14px;overflow:auto}
</style>
"""

INDEX_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>Retail Web</title>"
    + BASE_CSS +
    "</head><body><div class='wrap'>"
    "<h2>Retail Web Demo</h2>"
    "<div class='card'>"
    "<p class='muted'>Welcome to the sample storefront. Click to run the end-to-end flow.</p>"
    "<div class='row'>"
    "<a class='btn' href='/checkout'>Start Checkout</a>"
    "</div>"
    "</div></div></body></html>"
)

CHECKOUT_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>Checkout</title>"
    + BASE_CSS +
    "</head><body><div class='wrap'>"
    "<h2>Checkout</h2>"
    "<div class='card'>"
    "<p class='muted'>This step calls <code>retail-api</code> (inventory → order → payment) with OpenTelemetry context propagation.</p>"
    "<div class='row'>"
    "<button id='go' class='btn'>Confirm Checkout</button>"
    "<button id='again' class='btn' style='background:#a7f3d0;color:#064e3b' disabled>Run Again</button>"
    "</div>"
    "<div style='margin-top:12px'><span id='status' class='pill'>Idle</span></div>"
    "<h3 style='margin:16px 0 8px'>Result</h3>"
    "<pre id='out' class='muted'>Click “Confirm Checkout” to execute the flow.</pre>"
    "</div></div>"
    "<script>"
    "const go=document.getElementById('go');"
    "const again=document.getElementById('again');"
    "const statusEl=document.getElementById('status');"
    "const out=document.getElementById('out');"
    "async function runCheckout(){"
      "go.disabled=true; again.disabled=true; statusEl.textContent='Running…';"
      "try{"
        "const r=await fetch('/checkout/execute',{method:'POST',headers:{'Accept':'application/json'}});"
        "const ct=(r.headers.get('content-type')||'').toLowerCase();"
        "const text=await r.text();"
        "let payload=text;"
        "if(ct.indexOf('application/json')>=0){try{payload=JSON.parse(text);}catch(e){payload=text;}}"
        "out.textContent=(typeof payload==='string')?payload:JSON.stringify(payload,null,2);"
        "statusEl.textContent = r.ok ? 'Success' : ('HTTP ' + r.status);"
        "statusEl.style.background = r.ok ? '#10b981' : '#ef4444';"
        "statusEl.style.color = r.ok ? '#052e16' : '#450a0a';"
      "}catch(e){"
        "statusEl.textContent='Error'; out.textContent=String(e);"
        "statusEl.style.background='#ef4444'; statusEl.style.color='#450a0a';"
      "}finally{again.disabled=false; go.disabled=false;}"
    "}"
    "go.onclick=runCheckout; again.onclick=runCheckout;"
    "</script></body></html>"
)

# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def _json_or_text(resp: requests.Response):
    ct = (resp.headers.get("content-type") or "").lower()
    if "application/json" in ct:
        try:
            return resp.json(), None
        except ValueError as e:
            return None, f"invalid json: {e}"
    return None, resp.text[:4000]

# ---------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------
@app.get("/healthz")
def health():
    # No custom span here; /healthz is excluded from auto-instr to keep topology clean.
    tid, sid = current_trace_span_ids()
    return annotate_response(make_response(
        jsonify(ok=True, host=socket.gethostname(), trace_id=tid, span_id=sid), 200))

@app.get("/")
def index():
    return INDEX_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

@app.get("/checkout")
def checkout_page():
    return CHECKOUT_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

@app.post("/checkout/execute")
def checkout_execute():
    t0 = time.time()

    server_span = trace.get_current_span()
    with tracer.start_as_current_span("web.stage.checkout") as span_checkout:
        span_checkout.set_attribute("retail.flow", "checkout")
        server_span.set_attribute("retail.flow", "checkout")  
        #app.logger.info("checkout started")
        try:
            # 1) Inventory
            with tracer.start_as_current_span("web.stage.inventory") as s1:
                stage = "check_inventory"
                s1.set_attribute("retail.stage", stage)         
                server_span.set_attribute("retail.stage", stage)  
                server_span.add_event("stage", {"retail.stage": stage})
                #app.logger.info("stage started: check_inventory")
                inv_t0 = time.time()
                inv_r = requests.get(f"{API_BASE}/inventory/check",
                                     timeout=5, headers={"Accept": "application/json", "Connection": "close"})
                inv_ms = int((time.time() - inv_t0) * 1000)
                #app.logger.info(f"stage completed: check_inventory status={inv_r.status_code} latency_ms={inv_ms}")

            if inv_r.status_code >= 400:
                app.logger.warning(f"stage failed: check_inventory status={inv_r.status_code}")
                return annotate_response(make_response(jsonify(
                    ok=False, step="inventory", status=inv_r.status_code, body=inv_r.text), 502))
            inv, inv_text = _json_or_text(inv_r)
            if inv is None:
                app.logger.warning("stage failed: check_inventory invalid_json=true")
                return annotate_response(make_response(jsonify(ok=False, step="inventory", body=inv_text), 502))
            
            # 2) Charge payment
            with tracer.start_as_current_span("web.stage.payment") as s3:
                stage = "charge_payment"
                s3.set_attribute("retail.stage", stage)
                server_span.set_attribute("retail.stage", stage)
                server_span.add_event("stage", {"retail.stage": stage})
                #app.logger.info("stage started: charge_payment")
                pay_t0 = time.time()
                pay_r = requests.get(f"{API_BASE}/payment/charge",
                                     timeout=5, headers={"Accept": "application/json", "Connection": "close"})
                pay_ms = int((time.time() - pay_t0) * 1000)
                #app.logger.info(f"stage completed: charge_payment status={pay_r.status_code} latency_ms={pay_ms}")
                
            if pay_r.status_code >= 400:
                app.logger.warning(f"stage failed: charge_payment status={pay_r.status_code}")
                return annotate_response(make_response(jsonify(
                    ok=False, step="payment", status=pay_r.status_code, body=pay_r.text), 502))
            payment, payment_text = _json_or_text(pay_r)
            if payment is None:
                app.logger.warning("stage failed: charge_payment invalid_json=true")
                return annotate_response(make_response(jsonify(ok=False, step="payment", body=payment_text), 502))

            # 3) Create order
            with tracer.start_as_current_span("web.stage.order") as s2:
                stage = "create_order"
                s2.set_attribute("retail.stage", stage)
                server_span.set_attribute("retail.stage", stage)
                server_span.add_event("stage", {"retail.stage": stage})
                #app.logger.info("stage started: create_order")
                order_t0 = time.time()
                order_r = requests.get(f"{API_BASE}/order/create",
                                       timeout=5, headers={"Accept": "application/json", "Connection": "close"})
                
                order_ms = int((time.time() - order_t0) * 1000)
                #app.logger.info(f"stage completed: create_order status={order_r.status_code} latency_ms={order_ms}")
            if order_r.status_code >= 400:
                app.logger.warning(f"stage failed: create_order status={order_r.status_code}")
                return annotate_response(make_response(jsonify(
                    ok=False, step="order", status=order_r.status_code, body=order_r.text), 502))
            order, order_text = _json_or_text(order_r)
            if order is None:
                app.logger.warning("stage failed: create_order invalid_json=true")
                return annotate_response(make_response(jsonify(ok=False, step="order", body=order_text), 502))
            
            latency_ms = int((time.time() - t0) * 1000)
            tid, sid = current_trace_span_ids()
            out = {
                "ok": True, 
                "latency_ms": latency_ms,
                "inventory": inv, 
                "order": order, 
                "payment": payment,
                "host": socket.gethostname(), 
                "trace_id": tid, 
                "span_id": sid,
                }
            return annotate_response(make_response(jsonify(out), 200))

        except requests.RequestException as e:
            # Network errors are “real” and worth surfacing in the trace UI
            span_checkout.record_exception(e)
            span_checkout.set_status(Status(StatusCode.ERROR, f"network_error: {type(e).__name__}"))
            server_span.record_exception(e)
            server_span.set_status(Status(StatusCode.ERROR, f"network_error: {type(e).__name__}"))

            app.logger.exception(f"checkout network error: {type(e).__name__}")
            return annotate_response(make_response(
                jsonify(ok=False, error="Downstream service unavailable"), 502
            ))
        except Exception as e:
            # Catch-all so you never “fall off” without a return, and the trace shows why
            span_checkout.record_exception(e)
            span_checkout.set_status(Status(StatusCode.ERROR, f"unexpected_error: {type(e).__name__}"))
            server_span.record_exception(e)
            server_span.set_status(Status(StatusCode.ERROR, f"unexpected_error: {type(e).__name__}"))

            app.logger.exception(f"checkout unexpected error: {type(e).__name__}")
            return annotate_response(make_response(
                jsonify(ok=False, error="Unexpected error"), 500
            ))
        
@app.get("/demo/load")
def demo_load():
    """
    Simple in-app load generator for screenshots.
    Example:
      /demo/load?n=40&sleep_ms=100
    """
    n = int(os.getenv("DEMO_LOAD_N_DEFAULT", "40"))
    sleep_ms = int(os.getenv("DEMO_LOAD_SLEEP_MS_DEFAULT", "100"))
    try:
        n = int((__import__("flask").request.args.get("n") or n))
        sleep_ms = int((__import__("flask").request.args.get("sleep_ms") or sleep_ms))
    except Exception:
        pass

    t0 = time.time()
    ok = 0
    fail = 0
    latencies = []

    # Use the existing flow so you get the SAME trace topology
    for _ in range(n):
        r0 = time.time()
        try:
            r = requests.post("http://127.0.0.1:8080/checkout/execute", timeout=10, headers={"Connection": "close"},)
            if r.status_code < 400:
                ok += 1
            else:
                fail += 1
        except Exception:
            fail += 1
        latencies.append(int((time.time() - r0) * 1000))
        time.sleep(max(0, sleep_ms) / 1000.0)

    total_ms = int((time.time() - t0) * 1000)
    latencies_sorted = sorted(latencies)
    p50 = latencies_sorted[int(0.50 * (len(latencies_sorted) - 1))]
    p95 = latencies_sorted[int(0.95 * (len(latencies_sorted) - 1))]

    return annotate_response(make_response(jsonify({
        "ok": True,
        "requests": n,
        "success": ok,
        "fail": fail,
        "total_ms": total_ms,
        "p50_ms": p50,
        "p95_ms": p95,
        "min_ms": latencies_sorted[0],
        "max_ms": latencies_sorted[-1],
        "host": socket.gethostname(),
    }), 200))

# ---------------------------------------------------------------------
# Entrypoint (local dev only)
# ---------------------------------------------------------------------
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
