"""Cross-check homekit UUID names against the event-to-cloud key mapper."""
import json
import sys
import tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bin'))
import aio_bridge
import event_listener
for uuid,clouddest in [('00000011-0000-1000-8000-0026BB765291','temperature'),
                       ('00000010-0000-1000-8000-0026BB765291','humidity'),
                       ('00000093-0000-1000-8000-0026BB765291','co2')]:
    hap_name=aio_bridge.char_name(uuid)
    with tempfile.TemporaryDirectory() as tmp:
        event_listener.STATE=Path(tmp)/'state.json'
        event_listener.STATE.write_text(json.dumps({'values':{'module.sensor.'+clouddest:42}}))
        assert event_listener.local_candidates(hap_name)==['module.sensor.'+clouddest],(hap_name,clouddest)
        print('PASS HAP -> Loxone semantic mapping', hap_name, '=>', clouddest)
assert event_listener.normalize_local_value('humidity.current',0.5)==0.5
assert event_listener.normalize_local_value('relative-humidity.current',0.5)==0.5
assert event_listener.normalize_local_value('humidity.current',55.5)==55.5
print('PASS humidity HAP percentages are not erroneously multiplied by 100')
