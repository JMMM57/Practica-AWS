import logging
from flask import Flask, jsonify, render_template_string, request

application = Flask(__name__)
APP_VERSION = "v2.0"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("paas-delivery")

HTML = """<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8"><title>Calculadora de Entregas ({{ version }})</title>
  <style>
    body{font-family:system-ui,sans-serif;background:#ecfdf5;padding:24px;color:#0f172a}
    .card{max-width:520px;margin:0 auto;background:#fff;padding:24px;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,.08)}
    .badge{background:#bbf7d0;color:#166534;padding:4px 10px;border-radius:999px;font-weight:700;font-size:.85rem}
    input,select,button{width:100%;padding:9px;margin:8px 0;box-sizing:border-box;border-radius:6px;border:1px solid #cbd5e1}
    button{background:#059669;color:#fff;border:none;font-weight:600;cursor:pointer}
    .ok{background:#dcfce7;color:#166534;padding:12px;border-radius:6px;margin-top:12px}
    .err{background:#fee2e2;color:#991b1b;padding:12px;border-radius:6px;margin-top:12px}
  </style>
</head>
<body>
  <div class="card">
    <h2>Calculadora de Tiempos de Entrega <span class="badge">{{ version }}</span></h2>
    <p>Nueva regla v2.0: manejo especial (&gt;20 kg suma +2 dias), costo estimado y opcion de envio expres.</p>
    <form method="post">
      <label>Distancia (km, 1 a 5000):</label>
      <input type="number" step="1" name="distance_km" value="{{ distance_km }}" required>
      <label>Peso del paquete (kg, 0.1 a 500):</label>
      <input type="number" step="0.1" name="weight_kg" value="{{ weight_kg }}" required>
      <label>Modalidad de envio:</label>
      <select name="express">
        <option value="no" {% if express == 'no' %}selected{% endif %}>Estandar</option>
        <option value="si" {% if express == 'si' %}selected{% endif %}>Expres (-1 dia, +$120 MXN)</option>
      </select>
      <button type="submit">Calcular entrega (v2.0)</button>
    </form>
    {% if result %}<div class="ok"><strong>Resultado ({{ result.version }}):</strong> {{ result.estimated_days }} dias habiles | Costo estimado: ${{ result.estimated_cost_mxn }} MXN.<br><small>{{ result.rule }}</small></div>{% endif %}
    {% if error %}<div class="err">{{ error }}</div>{% endif %}
  </div>
</body>
</html>"""


def calculate_delivery(distance_km: float, weight_kg: float, express: bool = False):
    if not (1 <= distance_km <= 5000):
        raise ValueError("La distancia debe estar entre 1 y 5000 km.")
    if not (0.1 <= weight_kg <= 500):
        raise ValueError("El peso debe estar entre 0.1 y 500 kg.")
    # Regla v2.0: manejo especial (>20 kg suma 2 dias en lugar de 1) + costo estimado + opcion expres
    days = 1 + int(distance_km // 400) + (2 if weight_kg > 20 else 0)
    cost = round(80.0 + distance_km * 0.25 + weight_kg * 4.0, 2)
    if express:
        days = max(1, days - 1)
        cost = round(cost + 120.0, 2)
    return {
        "version": APP_VERSION,
        "distance_km": distance_km,
        "weight_kg": weight_kg,
        "express": express,
        "estimated_days": days,
        "estimated_cost_mxn": cost,
        "rule": "v2.0: manejo especial >20kg (+2 dias) + tarifa estimada + opcion expres",
    }


@application.get("/health")
def health():
    return jsonify({"status": "ok"}), 200


@application.route("/", methods=["GET", "POST"])
def index():
    result, error = None, None
    distance_km = request.form.get("distance_km", "600")
    weight_kg = request.form.get("weight_kg", "25")
    express = request.form.get("express", "no")
    if request.method == "POST":
        try:
            result = calculate_delivery(float(distance_km), float(weight_kg), express == "si")
            logger.info("version=%s calc_ok distance=%s weight=%s days=%s", APP_VERSION, distance_km, weight_kg, result["estimated_days"])
        except (ValueError, TypeError) as exc:
            error = str(exc)
            logger.warning("version=%s calc_error=%s", APP_VERSION, error)
    return render_template_string(HTML, version=APP_VERSION, distance_km=distance_km, weight_kg=weight_kg, express=express, result=result, error=error)


@application.post("/api/calculate")
def api_calculate():
    data = request.get_json(silent=True) or {}
    try:
        res = calculate_delivery(float(data.get("distance_km")), float(data.get("weight_kg")), bool(data.get("express", False)))
        logger.info("version=%s api_ok distance=%s weight=%s days=%s", APP_VERSION, res["distance_km"], res["weight_kg"], res["estimated_days"])
        return jsonify(res), 200
    except (ValueError, TypeError) as exc:
        logger.warning("version=%s api_invalid=%s", APP_VERSION, exc)
        return jsonify({"version": APP_VERSION, "error": str(exc)}), 400


if __name__ == "__main__":
    application.run(host="0.0.0.0", port=5000)
