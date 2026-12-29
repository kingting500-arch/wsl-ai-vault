"""Use a separate Linux Chrome profile and a local test page; leave the user's UI alone."""
import json
import subprocess
from pathlib import Path

root=Path(__file__).resolve().parents[1]
script=r'''
import html,json,re,subprocess,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
folder=Path.home()/'.cache/arizona-sandbox-webrtc-test'
folder.mkdir(parents=True,exist_ok=True)
page="""<!doctype html><html><head><meta charset="utf-8"></head><body><pre id="result">pending</pre><script>
(async()=>{
 const candidates=[]; let finished=false;
 const pc=new RTCPeerConnection({iceServers:[{urls:'stun:stun.l.google.com:19302'}]});
 function finish(reason){if(finished)return; finished=true;
  const result={supported:true,reason,ice_state:pc.iceGatheringState,candidate_count:candidates.length};
  document.getElementById('result').textContent=JSON.stringify(result); pc.close();
  fetch('/result',{method:'POST',body:JSON.stringify(result)});}
 pc.onicecandidate=e=>{if(e.candidate)candidates.push(e.candidate.candidate);else finish('gathering_complete');};
 pc.createDataChannel('probe');
 try{await pc.setLocalDescription(await pc.createOffer());}catch(e){finish('error');}
 setTimeout(()=>finish('timeout'),20000);
})().catch(()=>{document.getElementById('result').textContent=JSON.stringify({supported:false,reason:'exception'});});
</script>"""
done=threading.Event()
observed={}
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_POST(self):
  if self.path!='/result':self.send_error(404);return
  observed.update(json.loads(self.rfile.read(int(self.headers.get('Content-Length','0')))))
  self.send_response(200);self.end_headers();self.wfile.write(b'ok');done.set()
 def do_GET(self):
  if self.path!='/':self.send_error(404);return
  self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
  self.wfile.write(page.encode());self.wfile.flush()
  done.wait(23)
  self.wfile.write(b'</body></html>');self.wfile.flush()
server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
process=subprocess.run(['/usr/bin/google-chrome-stable','--headless','--no-first-run','--disable-background-networking',
 '--user-data-dir='+str(folder/'profile'),'--dump-dom','http://127.0.0.1:'+str(server.server_port)+'/'],capture_output=True,text=True,timeout=30)
server.shutdown()
result=observed or {'reason':'probe_result_unavailable'}
result['chrome_exit']=process.returncode
result['profile']='independent_test_profile_with_same_managed_policies'
result['passed']=result.get('reason')=='gathering_complete' and result.get('ice_state')=='complete' and result.get('candidate_count')==0 and process.returncode==0
print(json.dumps(result))
'''
result=subprocess.run(['wsl','-d','claude-az','-u','dev','--cd','/home/dev/workspace','--exec','python3','-'],
                       input=script.encode(),capture_output=True,timeout=35)
if result.returncode:
    print(json.dumps({'exit':result.returncode,'error':result.stderr.decode(errors='replace')}))
    raise SystemExit(result.returncode)
report=json.loads(result.stdout)
(root/'validation/webrtc.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
