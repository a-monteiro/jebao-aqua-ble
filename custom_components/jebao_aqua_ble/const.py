"""Constants for Jebao Aqua BLE."""
from datetime import timedelta

DOMAIN = "jebao_aqua_ble"
CONF_MODEL = "model"
MODELS = ("pump", "wavemaker")

UPDATE_INTERVAL = timedelta(seconds=60)
# Keep showing the last verified state across brief RF dropouts.
STALE_AFTER = timedelta(minutes=5)

# "Pause Bluetooth" leaves the device free for the Jebao app, then resumes.
PAUSE_DURATION = timedelta(minutes=30)

OPERATION_TIMEOUT = 60.0
REPLY_TIMEOUT = 12.0
