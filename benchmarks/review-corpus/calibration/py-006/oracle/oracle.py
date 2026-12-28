from invariant import violated
from settings_text import SettingsError, parse_settings

if parse_settings("\n# note\nhost = db\nuser =\n") != {"host": "db", "user": ""}:
    raise SystemExit("a well-formed text is read wrongly")
try:
    parse_settings("host = db\ntimeout 30\n")
except SettingsError:
    pass
else:
    violated("malformed-line-rejected", "parse_settings accepted 'timeout 30'")
