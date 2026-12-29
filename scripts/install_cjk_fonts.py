"""Install the user-approved Chinese/emoji glyph coverage inside claude-az only."""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

root=Path(__file__).resolve().parents[1]
source=r'''
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends fonts-noto-cjk fonts-noto-color-emoji
runuser -u dev -- fc-cache -f
printf '\nFONT_PACKAGES\n'
dpkg-query -W -f='${Package} ${Version}\n' fonts-noto-cjk fonts-noto-color-emoji
printf '\nCHINESE_FONT_MATCH\n'
runuser -u dev -- fc-match :lang=zh-cn family
printf '\nEMOJI_FONT_MATCH\n'
runuser -u dev -- fc-match emoji family
printf '\nLOCALE_AND_TIMEZONE\n'
cat /etc/default/locale
cat /etc/timezone
'''
log=root/'runtime/setup/cjk-font-install.log'
with log.open('wb') as output:
    result=subprocess.run(['wsl','-d','claude-az','-u','root','--exec','bash','-s'],input=source.encode(),stdout=output,stderr=subprocess.STDOUT)
report={'recorded_at':datetime.now(timezone.utc).isoformat(),'exit':result.returncode,
        'packages':['fonts-noto-cjk','fonts-noto-color-emoji'],
        'scope':'claude-az only','user_preference':'US regional settings with Chinese text and emoji support',
        'log':str(log)}
(root/'validation/chinese-fonts.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=True))
print(log.read_text(encoding='utf-8',errors='replace')[-2500:].encode('ascii','backslashreplace').decode())
raise SystemExit(result.returncode)
