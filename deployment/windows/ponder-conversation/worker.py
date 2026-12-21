"""Local-only model worker. No shell, trading clients or inbound network listener."""
import json
from pathlib import Path
import sys
import time
from urllib.request import build_opener,ProxyHandler,Request,HTTPRedirectHandler
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ponder_conversation.model import generate


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def main():
    folder=Path(__file__).resolve().parent
    config=json.loads((folder/'worker.json').read_text())
    local=json.loads((Path.home()/'.ollama/server.json').read_text())
    if local.get('disable_ollama_cloud') is not True:raise ValueError('Enable local-only Ollama and restart it first')
    if not config.get('model'):raise ValueError('Set the name of an already installed local model in worker.json')
    opener=build_opener(ProxyHandler({}),NoRedirect())
    def post(path,payload):
        request=Request('https://dashboard.ponderinvestai.com/api/ponder/talk/worker/'+path,
                        json.dumps(payload).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+config['token']},method='POST')
        with opener.open(request,timeout=12) as response:raw=response.read(65537)
        if len(raw)>65536:raise ValueError('Oversized job')
        return json.loads(raw)
    print('Ponder conversation worker ready. Press Ctrl+C to stop. No trades or commands can be executed.')
    while True:
        try:
            job=post('claim',{}).get('job')
            if job:
                try:answer=generate(job['payload'],config['model'])
                except Exception:
                    post('result',{'id':job['id'],'lease':job['lease'],'error':'LOCAL_MODEL_UNAVAILABLE'})
                else:post('result',{'id':job['id'],'lease':job['lease'],'answer':answer})
        except Exception as error:print('Conversation not completed:',type(error).__name__)
        time.sleep(3)


if __name__=='__main__':main()
