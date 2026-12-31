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
  :root { --bg:#eef3f1; --card:#ffffff; --ink:#12302a; --muted:#4c635d; --brand:#0b6b50; --line:#d5e0dc; --bad:#b3261e }
  * { box-sizing:border-box }
  body { margin:0; background:var(--bg); color:var(--ink); font:17px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif }
  a { color:var(--brand) }
  a:focus-visible, button:focus-visible, summary:focus-visible { outline:3px solid #f5b83d; outline-offset:3px }
  .wrap { max-width:1080px; margin:0 auto; padding:0 24px }
  header { background:var(--card); border-bottom:1px solid var(--line) }
  header .wrap { min-height:72px; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:16px }
  .logo { display:flex; align-items:center; gap:12px; min-height:44px; font-weight:750; font-size:19px; color:var(--ink); text-decoration:none }
  .navlink { display:inline-flex; align-items:center; min-height:44px; font-weight:650 }
  footer { padding-top:32px; padding-bottom:40px; color:var(--muted); font-size:15px }
  h1, h2 { line-height:1.2 }
  .btn { display:inline-flex; align-items:center; justify-content:center; min-height:54px; padding:0 28px; border:0; border-radius:12px; background:var(--brand); color:#fff; font:inherit; font-weight:700; font-size:18px; text-decoration:none; cursor:pointer }
  .btn:disabled { opacity:.65; cursor:wait }
  .art { background:#f5b83d; border-radius:24px; padding:40px 32px; display:flex; justify-content:center }
  .art svg { width:100%; max-width:360px; height:auto; display:block }

  .hero { display:flex; flex-wrap:wrap; align-items:center; gap:48px; padding-top:64px; padding-bottom:40px }
  .hero > div { flex:1 1 320px; min-width:0 }
  .hero h1 { margin:0; font-size:clamp(38px,5.2vw,58px); line-height:1.06; letter-spacing:-.025em; font-weight:780 }
  .hero p { margin:22px 0; font-size:19px; color:var(--muted); max-width:46ch }

  .title { margin:48px 0 28px; font-size:40px; letter-spacing:-.02em; font-weight:780 }
  .cols { display:flex; flex-wrap:wrap; align-items:flex-start; gap:28px }
  .card { background:var(--card); border-radius:20px; min-width:0 }
  .item { flex:1 1 290px; padding:24px; display:flex; flex-direction:column; gap:20px }
  .item .art { border-radius:12px; padding:22px }
  .item .art svg { max-width:190px }
  .price { display:flex; justify-content:space-between; gap:16px }
  .price h2 { margin:0; font-size:21px }
  .price strong { font-size:21px }
  .muted { color:var(--muted) }
  .progress { flex:1.6 1 320px; padding:28px }
  .progress h2 { margin:0; font-size:26px }
  .progress.failed h2 { color:var(--bad) }
  #sub { margin:8px 0 0; color:var(--muted) }
  ol { list-style:none; margin:14px 0 0; padding:0 }
  li { display:flex; align-items:center; gap:16px; padding:16px 0; border-bottom:1px solid var(--line) }
  .dot { flex:none; width:36px; height:36px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-weight:750; font-size:16px; background:#e1eae7; color:#3d544e }
  li strong { display:block; font-size:18px }
  .note { color:var(--muted) }
  li.ok .dot { background:var(--brand); color:#fff }
  li.bad .dot { background:var(--bad); color:#fff }
  li.bad .note { color:var(--bad) }
  .trace { margin-top:22px; background:var(--bg); border-radius:12px; padding:16px 18px }
  .trace strong { display:block; font-size:16px }
  .trace code { display:block; font-size:15px; overflow-wrap:anywhere }
  details { margin-top:12px }
  summary { line-height:44px; cursor:pointer; font-weight:650; color:var(--brand) }
  pre { margin:0; background:var(--ink); color:#e3efea; border-radius:12px; padding:18px; font-size:14px; white-space:pre-wrap; overflow-wrap:anywhere }
  [hidden] { display:none !important }
</style>
"""

LOGO_SVG = (
    '<svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true">'
    '<rect width="30" height="30" rx="8" fill="#0b6b50"/>'
    '<path d="M7 9h16l1.5 14.5H5.5z" fill="#f5b83d"/>'
    '<path d="M11 13c0 5.5 8 5.5 8 0" fill="none" stroke="#12302a" stroke-width="2" stroke-linecap="round"/>'
    '</svg>'
)

PARCEL_SVG = (
    '<svg viewBox="0 0 320 240" aria-hidden="true">'
    '<ellipse cx="160" cy="212" rx="112" ry="12" fill="#d08f1c" opacity=".45"/>'
    '<path d="M160 60 262 100v72l-102 40z" fill="#0b6b50"/><path d="M160 60 58 100v72l102 40z" fill="#12805f"/>'
    '<path d="M160 22 262 62v38l-102 40L58 100V62z" fill="#12805f"/>'
    '<path d="M160 22 262 62 160 102 58 62z" fill="#3fa583"/>'
    '<path d="M160 102 262 62v110l-102 40z" fill="#0b6b50"/><path d="M160 102 58 62v110l102 40z" fill="#12805f"/>'
    '<path d="M96 47 198 87v30l22-9V78L118 38z" fill="#fff"/>'
    '<path d="M76 150l34 13M76 164l22 9" stroke="#fff" stroke-width="5" stroke-linecap="round"/>'
    '</svg>'
)


def _page(title, nav_link, main):
    """Wraps a page body in the shared header and footer."""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>" + title + "</title>" + BASE_CSS + "</head><body>"
        "<header><div class='wrap'>"
        "<a class='logo' href='/'>" + LOGO_SVG + "<span>Retail Demo</span></a>"
        + nav_link +
        "</div></header>"
        "<main class='wrap'>" + main + "</main>"
        "<footer class='wrap'>Demo only. No real payment is taken and nothing is shipped.</footer>"
        "</body></html>"
    )


INDEX_HTML = _page(
    "Retail Demo",
    "<a class='navlink' href='/checkout'>Checkout</a>",
    "<section class='hero'>"
    "<div>"
    "<h1>Place an order.<br>See everything it touches.</h1>"
    "<p>A sample store for learning observability: place a test order, then follow its trace.</p>"
    "<a class='btn' href='/checkout'>Start checkout</a>"
    "</div>"
    "<div class='art'>" + PARCEL_SVG + "</div>"
    "</section>",
)

# Fills in the checkout page from the reply of /checkout/execute.
# Text from the server is only ever set with textContent, never as HTML.
CHECKOUT_JS = """
<script>
const $ = (id) => document.getElementById(id);
const STEPS = ['inventory', 'order', 'payment'];   // the order the server calls them in

function setStep(name, kind, note) {
  const li = $('step-' + name);
  li.className = kind;
  li.querySelector('.dot').textContent =
    kind === 'ok' ? '\u2713' : kind === 'bad' ? '!' : String(STEPS.indexOf(name) + 1);
  li.querySelector('.note').textContent = note;
}

function setHeading(head, sub, failed) {
  $('head').textContent = head;
  $('sub').textContent = sub;
  $('sub').hidden = !sub;
  $('progress').classList.toggle('failed', !!failed);
}

function showResult(response, data) {
  if (response.ok && data && data.ok) {
    setHeading('Order placed', data.order.order_id + ', completed in ' + data.latency_ms + ' ms.');
    setStep('inventory', 'ok', data.inventory.qty + ' available');
    setStep('payment', 'ok', '$' + Number(data.payment.amount).toFixed(2) + ' charged');
    setStep('order', 'ok', data.order.qty + ' item ordered');
    return;
  }
  if (data && data.step === 'confirm') {   // paid, but not marked as paid
    setHeading('Order not confirmed', 'The payment was taken and the order is still pending.', true);
    setStep('inventory', 'ok', 'Completed');
    setStep('order', 'bad', 'Still pending');
    setStep('payment', 'ok', 'Charged');
    return;
  }
  const failedAt = STEPS.indexOf(data && data.step);
  if (failedAt < 0) {   // the server could not say which step failed
    setHeading('Checkout failed', (data && data.error) || ('HTTP ' + response.status), true);
    STEPS.forEach((name) => setStep(name, '', 'Unknown'));
    return;
  }
  const failed = {
    inventory: ['Stock check failed', 'The order was not created.'],
    payment: ['Payment didn\u2019t go through', data.cancelled
      ? 'The order was cancelled and the item returned to stock.'
      : 'The order could not be cancelled and is still pending.'],
    order: ['The order wasn\u2019t created', 'No payment was taken.']
  }[data.step];
  if (data.timed_out) {   // no answer, so we cannot know whether the charge went through
    failed[0] = 'Payment timed out';
    failed[1] += ' The payment may still have gone through.';
  }
  setHeading(failed[0], failed[1], true);
  STEPS.forEach((name, i) => {
    if (i < failedAt) setStep(name, 'ok', 'Completed');
    else if (i > failedAt) setStep(name, '', 'Not reached');
    else setStep(name, 'bad', data.status ? 'Failed with error ' + data.status : 'Failed');
  });
  if (data.step === 'payment' && data.cancelled) setStep('order', '', 'Cancelled');
}

async function runCheckout() {
  $('go').disabled = true;
  $('go').textContent = 'Working\u2026';
  setHeading('Placing your order\u2026', '');
  STEPS.forEach((name) => setStep(name, '', 'In progress'));
  $('result').hidden = true;
  try {
    const response = await fetch('/checkout/execute', { method: 'POST', headers: { 'Accept': 'application/json' } });
    const text = await response.text();
    let data = null;
    try { data = JSON.parse(text); } catch (e) { /* not JSON: shown as it is */ }
    showResult(response, data);
    // Failed replies have no trace_id in the body, so read the response header.
    const traceId = response.headers.get('x-trace-id') || (data && data.trace_id) || '';
    $('trace-id').textContent = traceId;
    $('trace').hidden = !traceId;
    $('raw').textContent = data ? JSON.stringify(data, null, 2) : text;
    $('result').hidden = false;
  } catch (e) {
    setHeading('Checkout failed', String(e), true);
    STEPS.forEach((name) => setStep(name, '', 'Unknown'));
  } finally {
    $('go').disabled = false;
    $('go').textContent = 'Run again';
  }
}

$('go').addEventListener('click', runCheckout);
</script>
"""


def _step(number, name, label):
    return (
        "<li id='step-" + name + "'><span class='dot' aria-hidden='true'>" + str(number) + "</span>"
        "<span><strong>" + label + "</strong><span class='note'>Not started</span></span></li>"
    )


CHECKOUT_HTML = _page(
    "Checkout",
    "<a class='navlink' href='/'>Back to store</a>",
    "<h1 class='title'>Checkout</h1>"
    "<div class='cols'>"
    "<section class='card item'>"
    "<div class='art'>" + PARCEL_SVG + "</div>"
    "<div class='price'><div><h2>Demo item</h2><span class='muted'>Quantity 1</span></div><strong>$19.99</strong></div>"
    "<button type='button' id='go' class='btn'>Confirm checkout</button>"
    "</section>"
    "<section class='card progress' id='progress'>"
    "<div role='status'><h2 id='head'>Ready when you are</h2><p id='sub' hidden></p></div>"
    "<ol>"
    + _step(1, "inventory", "Check stock")
    + _step(2, "order", "Create order")
    + _step(3, "payment", "Take payment") +
    "</ol>"
    "<div id='result' hidden>"
    "<div class='trace' id='trace'><strong>Trace ID</strong><code id='trace-id'></code></div>"
    "<details><summary>Technical details</summary><pre id='raw'></pre></details>"
    "</div>"
    "</section>"
    "</div>" + CHECKOUT_JS,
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

def _cancel_order(order_id):
    """Cancel a pending order and return its stock. Never raises; returns True if it worked."""
    with tracer.start_as_current_span("web.stage.cancel") as span:
        span.set_attribute("retail.order_id", order_id)
        try:
            r = requests.get(f"{API_BASE}/order/cancel", params={"order_id": order_id},
                             timeout=5, headers={"Accept": "application/json", "Connection": "close"})
            if r.status_code < 400:
                return True
            span.set_status(Status(StatusCode.ERROR, f"cancel_failed: {r.status_code}"))
        except requests.RequestException as e:
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, f"cancel_failed: {type(e).__name__}"))
        app.logger.error(f"order cancel failed order_id={order_id}")
        return False

def _mark_failed(response, *spans):
    """Turn the business spans red when the API answered with an error."""
    if response.status_code >= 400:
        for span in spans:
            span.set_status(Status(StatusCode.ERROR, f"http_{response.status_code}"))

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
                _mark_failed(inv_r, s1, span_checkout)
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
            
            # 2) Create order (it stays PENDING until the payment succeeds)
            with tracer.start_as_current_span("web.stage.order") as s2:
                stage = "create_order"
                s2.set_attribute("retail.stage", stage)
                server_span.set_attribute("retail.stage", stage)
                server_span.add_event("stage", {"retail.stage": stage})
                #app.logger.info("stage started: create_order")
                order_t0 = time.time()
                order_r = requests.get(f"{API_BASE}/order/create",
                                       timeout=5, headers={"Accept": "application/json", "Connection": "close"})
                _mark_failed(order_r, s2, span_checkout)
                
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
            
            order_id = order.get("order_id")
            if not order_id:
                app.logger.warning("stage failed: create_order missing_order_id=true")
                return annotate_response(make_response(jsonify(ok=False, step="order", body=order), 502))

            # 3) Charge payment for that order. If it fails for any reason, cancel the order.
            # Note: after a timeout we cannot know whether the charge went through; this demo cancels.
            payment = None
            try:
                with tracer.start_as_current_span("web.stage.payment") as s3:
                    stage = "charge_payment"
                    s3.set_attribute("retail.stage", stage)
                    s3.set_attribute("retail.order_id", order_id)
                    server_span.set_attribute("retail.stage", stage)
                    server_span.add_event("stage", {"retail.stage": stage})
                    pay_r = requests.get(f"{API_BASE}/payment/charge", params={"order_id": order_id},
                                         timeout=5, headers={"Accept": "application/json", "Connection": "close"})
                    _mark_failed(pay_r, s3, span_checkout)
                if pay_r.status_code < 400:
                    payment, payment_text = _json_or_text(pay_r)
            except requests.RequestException as e:
                timed_out = isinstance(e, requests.Timeout)
                reason = "payment_timeout" if timed_out else f"network_error: {type(e).__name__}"
                for span in (span_checkout, server_span):
                    span.set_status(Status(StatusCode.ERROR, reason))
                app.logger.error(f"stage failed: charge_payment {reason} order_id={order_id}")
                cancelled = _cancel_order(order_id)
                code = 504 if timed_out else 502
                return annotate_response(make_response(jsonify(
                    ok=False, step="payment", status=code, error=reason,
                    order_id=order_id, cancelled=cancelled, timed_out=timed_out), code))

            if payment is None:
                app.logger.warning(f"stage failed: charge_payment status={pay_r.status_code}")
                cancelled = _cancel_order(order_id)
                return annotate_response(make_response(jsonify(
                    ok=False, step="payment", status=pay_r.status_code, body=pay_r.text,
                    order_id=order_id, cancelled=cancelled), 502))

            # 4) Mark the order as paid
            with tracer.start_as_current_span("web.stage.confirm") as s4:
                stage = "confirm_order"
                s4.set_attribute("retail.stage", stage)
                s4.set_attribute("retail.order_id", order_id)
                server_span.set_attribute("retail.stage", stage)
                server_span.add_event("stage", {"retail.stage": stage})
                confirm_r = requests.get(f"{API_BASE}/order/confirm", params={"order_id": order_id},
                                         timeout=5, headers={"Accept": "application/json", "Connection": "close"})
                _mark_failed(confirm_r, s4, span_checkout)
            if confirm_r.status_code >= 400:
                # The money has been taken, so do NOT cancel. The order stays PENDING for follow-up.
                app.logger.error(f"stage failed: confirm_order status={confirm_r.status_code} order_id={order_id}")
                return annotate_response(make_response(jsonify(
                    ok=False, step="confirm", status=confirm_r.status_code, body=confirm_r.text,
                    order_id=order_id), 502))
            order["status"] = "PAID"
            
            latency_ms = int((time.time() - t0) * 1000)
            app.logger.info(f"checkout completed order_id={order_id} latency_ms={latency_ms}")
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
    args = __import__("flask").request.args
    try:
        n = int(args.get("n", n))
        sleep_ms = int(args.get("sleep_ms", sleep_ms))
    except ValueError:
        n = 0
    # Limits, so one request cannot empty the store or keep the app busy.
    if not (1 <= n <= 50 and 0 <= sleep_ms <= 1000):
        return annotate_response(make_response(jsonify({
            "ok": False,
            "error": "Use a whole number for n (1 to 50) and sleep_ms (0 to 1000).",
        }), 400))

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
