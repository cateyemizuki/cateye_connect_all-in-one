"""Build the self-contained MaiBot page without the local secret controls."""
import argparse
import re
from pathlib import Path

client_root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description="Generate the MaiBot panel HTML from the local WebUI source.")
parser.add_argument(
    "--dest",
    type=Path,
    default=client_root.parent / "cateye_connect_all-in-one_on_maibot" / "webui" / "index.html",
    help="Target MaiBot plugin webui/index.html path",
)
args = parser.parse_args()

source = client_root / "framework/webui/static/index.html"
dest = args.dest
html = source.read_text(encoding="utf-8").replace('data-side="local"', 'data-side="remote"')
html = re.sub(r'<!-- local-only -->.*?<!-- /local-only -->', '', html, flags=re.S)
html = re.sub(r'// local-only\n.*?// /local-only\n', '', html, flags=re.S)
for key in ("scheme", "address", "token", "ca_file", "insecure", "peek", "password",
            "webui_host", "webui_port", "webui_enabled", "addBinding", "retry"):
    assert html.count(f'id="{key}"') == 1
    html = html.replace(f'id="{key}"', f'id="{key}" disabled')
html = html.replace('type="password" id="token" disabled autocomplete="new-password"',
                    'type="text" id="token" disabled autocomplete="off"')
html = html.replace('id="password" disabled type="password" autocomplete="new-password"',
                    'id="password" disabled type="text" autocomplete="off"')
assert all(name not in html for name in ("hideToken()", "reveal-token", "savedVisible", "local-only"))
dest.write_text(html, encoding="utf-8", newline="\n")
