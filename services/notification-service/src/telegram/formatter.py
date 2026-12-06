"""Turns an alert event (JSON published by the alert service) into the text of a Telegram message.

The advice lines are written for a TOMATO crop. Languages: "en" and "fr" (NOTIFY_LANGUAGE).
"""

from datetime import datetime

UNITS = {"temperature": "°C", "humidity": "%", "soil_humidity": "%"}

TEXTS = {
    "en": {
        "names": {"temperature": "Temperature", "humidity": "Air humidity", "soil_humidity": "Soil humidity"},
        "sensor": "Sensor", "time": "Time", "reminder": "🔁 Reminder: this problem is still active.",
        "fire_title": "🔥🔥 FIRE ALERT 🔥🔥",
        "fire_temperature": "Temperature: {v} {u} (fire limit: {limit} {u})",
        "fire_humidity": "Air humidity: {v} % (dry air limit: {limit} %)",
        "fire_humidity_plain": "Air humidity: {v} %",
        "soil": "Soil humidity: {v} %",
        "fire_action": "🚨 Possible fire! Go and check the field immediately. If it is confirmed, call the emergency services.",
        "fire_resolved_title": "✅ Fire alert closed",
        "fire_resolved": "The temperature is back to {v} {u}. Check the field to be sure that the fire is out.",
        "title": {
            ("temperature", "above_max"): "⚠️ Temperature too HIGH",
            ("temperature", "below_min"): "⚠️ Temperature too LOW",
            ("humidity", "above_max"): "⚠️ Air too HUMID",
            ("humidity", "below_min"): "⚠️ Air too DRY",
            ("soil_humidity", "above_max"): "⚠️ Soil too WET",
            ("soil_humidity", "below_min"): "⚠️ Soil too DRY",
        },
        "limit_max": "{name}: {v} {u} (maximum allowed: {limit} {u})",
        "limit_min": "{name}: {v} {u} (minimum allowed: {limit} {u})",
        "advice": {
            ("temperature", "above_max"): "👉 Heat stress: tomato flowers drop and fruits do not set. Ventilate, shade and irrigate.",
            ("temperature", "below_min"): "👉 Cold: growth slows down and the plants can be damaged. Protect them (cover, heating).",
            ("humidity", "above_max"): "👉 High risk of fungal diseases (mildew, late blight). Ventilate the greenhouse.",
            ("humidity", "below_min"): "👉 The plants lose water too fast. Mist or irrigate.",
            ("soil_humidity", "below_min"): "👉 The plants need water: irrigate now.",
            ("soil_humidity", "above_max"): "👉 Risk of root rot. Stop the irrigation and check the drainage.",
        },
        "resolved_title": "✅ Back to normal: {name}",
        "resolved": "{name} is back in the allowed range (now {v} {u}).",
        "offline_title": "📡 SENSOR INACTIVE",
        "offline": "No data for {silent} (limit: {limit}).",
        "offline_advice": "👉 Check the power supply, the Wi-Fi and the device.",
        "online_title": "✅ Sensor back online",
        "online": "The sensor sends data again.",
        "min": "min", "sec": "s", "startup": "✅ Notification service started. Alerts of the farm will be sent here.",
    },
    "fr": {
        "names": {"temperature": "Température", "humidity": "Humidité de l'air", "soil_humidity": "Humidité du sol"},
        "sensor": "Capteur", "time": "Heure", "reminder": "🔁 Rappel : le problème est toujours actif.",
        "fire_title": "🔥🔥 ALERTE INCENDIE 🔥🔥",
        "fire_temperature": "Température : {v} {u} (seuil incendie : {limit} {u})",
        "fire_humidity": "Humidité de l'air : {v} % (seuil d'air sec : {limit} %)",
        "fire_humidity_plain": "Humidité de l'air : {v} %",
        "soil": "Humidité du sol : {v} %",
        "fire_action": "🚨 Incendie possible ! Allez vérifier le champ immédiatement. Si c'est confirmé, appelez les secours.",
        "fire_resolved_title": "✅ Alerte incendie terminée",
        "fire_resolved": "La température est redescendue à {v} {u}. Vérifiez le champ pour être sûr que le feu est éteint.",
        "title": {
            ("temperature", "above_max"): "⚠️ Température trop ÉLEVÉE",
            ("temperature", "below_min"): "⚠️ Température trop BASSE",
            ("humidity", "above_max"): "⚠️ Air trop HUMIDE",
            ("humidity", "below_min"): "⚠️ Air trop SEC",
            ("soil_humidity", "above_max"): "⚠️ Sol trop HUMIDE",
            ("soil_humidity", "below_min"): "⚠️ Sol trop SEC",
        },
        "limit_max": "{name} : {v} {u} (maximum autorisé : {limit} {u})",
        "limit_min": "{name} : {v} {u} (minimum autorisé : {limit} {u})",
        "advice": {
            ("temperature", "above_max"): "👉 Stress thermique : les fleurs de tomate tombent et les fruits ne nouent pas. Aérez, ombrez et irriguez.",
            ("temperature", "below_min"): "👉 Froid : la croissance ralentit et les plants peuvent être abîmés. Protégez-les (bâche, chauffage).",
            ("humidity", "above_max"): "👉 Risque élevé de maladies fongiques (mildiou). Aérez la serre.",
            ("humidity", "below_min"): "👉 Les plants perdent l'eau trop vite. Brumisez ou irriguez.",
            ("soil_humidity", "below_min"): "👉 Les plants ont besoin d'eau : irriguez maintenant.",
            ("soil_humidity", "above_max"): "👉 Risque de pourriture des racines. Arrêtez l'irrigation et vérifiez le drainage.",
        },
        "resolved_title": "✅ Retour à la normale : {name}",
        "resolved": "{name} est revenue dans la plage autorisée (maintenant {v} {u}).",
        "offline_title": "📡 CAPTEUR INACTIF",
        "offline": "Aucune donnée depuis {silent} (limite : {limit}).",
        "offline_advice": "👉 Vérifiez l'alimentation, le Wi-Fi et le capteur.",
        "online_title": "✅ Capteur de nouveau en ligne",
        "online": "Le capteur envoie de nouveau des données.",
        "min": "min", "sec": "s", "startup": "✅ Service de notification démarré. Les alertes de la ferme seront envoyées ici.",
    },
}


def number(value):
    """12.0 -> "12", 36.24 -> "36.2", None -> "?"."""
    try:
        return f"{round(float(value), 1):g}"
    except (TypeError, ValueError):
        return "?"


def duration(seconds, t):
    try:
        seconds = int(round(float(seconds)))
    except (TypeError, ValueError):
        return "?"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} {t['min']} {rest} {t['sec']}" if minutes else f"{rest} {t['sec']}"


def when(stamp):
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%d %H:%M:%S UTC")
    except (TypeError, ValueError):
        return str(stamp or "?")


def startup_text(language):
    return TEXTS[language]["startup"]


def format_alert(alert, language="en"):
    """The Telegram text of one alert. Never raises on a missing field (shows "?")."""
    t = TEXTS[language]
    kind, status = alert.get("kind"), alert.get("status")
    metric, type_ = alert.get("metric"), alert.get("type")
    value, limit = alert.get("value"), alert.get("threshold")
    values = alert.get("values") or {}
    details = alert.get("details") or {}
    resolved = status == "resolved"
    head = f"{t['sensor']}: {alert.get('sensor_id', '?')}"
    foot = f"{t['time']}: {when(alert.get('timestamp'))}"
    reminder = [t["reminder"]] if alert.get("reminder") else []
    unit = UNITS.get(metric, "")

    if kind == "fire":
        if resolved:
            lines = [t["fire_resolved_title"], head, t["fire_resolved"].format(v=number(value), u="°C"), foot]
        else:
            lines = [t["fire_title"], head,
                     t["fire_temperature"].format(v=number(value), u="°C", limit=number(limit))]
            if details.get("fire_humidity_pct") is not None:
                lines.append(t["fire_humidity"].format(v=number(values.get("humidity")),
                                                       limit=number(details["fire_humidity_pct"])))
            elif values.get("humidity") is not None:
                lines.append(t["fire_humidity_plain"].format(v=number(values.get("humidity"))))
            if values.get("soil_humidity") is not None:
                lines.append(t["soil"].format(v=number(values.get("soil_humidity"))))
            lines += [foot] + reminder + [t["fire_action"]]
        return "\n".join(lines)

    if kind == "offline":
        if resolved:
            return "\n".join([t["online_title"], head, t["online"], foot])
        lines = [t["offline_title"], head,
                 t["offline"].format(silent=duration(value, t), limit=duration(limit, t)), foot]
        return "\n".join(lines + reminder + [t["offline_advice"]])

    # kind == "threshold"
    name = t["names"].get(metric, str(metric))
    if resolved:
        return "\n".join([
            t["resolved_title"].format(name=name), head,
            t["resolved"].format(name=name, v=number(value), u=unit), foot])
    title = t["title"].get((metric, type_), f"⚠️ {name}")
    line = (t["limit_max"] if type_ == "above_max" else t["limit_min"]).format(
        name=name, v=number(value), u=unit, limit=number(limit))
    lines = [title, head, line, foot] + reminder
    advice = t["advice"].get((metric, type_))
    if advice:
        lines.append(advice)
    return "\n".join(lines)
