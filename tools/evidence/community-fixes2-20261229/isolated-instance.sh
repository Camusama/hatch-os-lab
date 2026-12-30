W=$1; export DH=unix://$HOME/.colima-hatch/default/docker.sock
docker -H $DH rm -f hatch-iso-pg >/dev/null 2>&1
docker -H $DH run -d --rm --name hatch-iso-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55440:5432 postgres:16-alpine >/dev/null
for i in $(seq 60); do docker -H $DH exec hatch-iso-pg psql -qU postgres -h 127.0.0.1 -c 'select 1' >/dev/null 2>&1 && break; sleep .5; done
U=11111111-1111-4111-8111-111111111111
docker -H $DH exec -i hatch-iso-pg psql -qU postgres < $W/agent-backend/tests/supabase_stub.sql
docker -H $DH exec hatch-iso-pg psql -qU postgres -c "insert into auth.users values ('$U')"
cd $W/agent-backend
cat > /tmp/iso/run.py <<P
import os,subprocess,sys
from dotenv import dotenv_values
e={**os.environ,**{k:v for k,v in dotenv_values(os.path.expanduser('~/hatch-os-lab/agent-backend/.env')).items() if v}}
e.update(DATABASE_URL='postgresql://postgres:test@127.0.0.1:55440/postgres',AUTH_OWNER_UID='$U',EDGE_URL='http://127.0.0.1:9',HOME_API_URL='http://127.0.0.1:9',LOGINAGENT_URL='http://127.0.0.1:9',SUBAGENT_BASE_URL='http://127.0.0.1:2199',DOCKER_HOST='unix:///nonexistent',CELL_IDLE_SLEEP_MINUTES='999999',AGENT_LOOP_EVENTS_FILE='/tmp/iso/events.jsonl',HOST_WORKSPACE='/tmp/iso/ws',MCP_CONFIG='/tmp/iso/mcp.json',LANGGRAPH_API_DIR='/tmp/iso',PYTHONPATH='$W/agent-backend/src')
os.makedirs('/tmp/iso/ws',exist_ok=True); open('/tmp/iso/mcp.json','w').write('{}')
if sys.argv[1]=='migrate': sys.exit(subprocess.call([sys.executable,'../db/migrate.py'],env=e))
if sys.argv[1]=='serve': subprocess.Popen(['.venv/bin/langgraph','dev','--port','2199','--host','127.0.0.1','--no-browser','--no-reload','--n-jobs-per-worker','10'],env=e,stdin=subprocess.DEVNULL,stdout=open('/tmp/iso/log','wb'),stderr=subprocess.STDOUT,start_new_session=True)
if sys.argv[1]=='py': sys.exit(subprocess.call([sys.executable]+sys.argv[2:],env=e))
P
.venv/bin/python /tmp/iso/run.py migrate | tail -7; .venv/bin/python /tmp/iso/run.py serve
for i in $(seq 40); do curl -sf -m 2 localhost:2199/ok && break; sleep 1; done
