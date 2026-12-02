from datetime import datetime, timezone, timedelta
import json
from pathlib import Path

ist = timezone(timedelta(hours=5, minutes=30))
now_ist = datetime.now(ist)

payload = {
    "last_updated_ist": now_ist.strftime("%Y-%m-%d %H:%M IST"),
    "status": "Scheduled daily refresh active",
    "items": []
}

Path("actions.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
