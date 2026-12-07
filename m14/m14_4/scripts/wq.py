import socket,json,sys,time
def q(sock,msg,timeout=120):
    s=socket.socket(socket.AF_UNIX); s.settimeout(timeout); s.connect(sock); t=time.time()
    s.sendall((json.dumps(msg)+"\n").encode()); r=json.loads(s.makefile("r").readline()); r["client_s"]=round(time.time()-t,3); return r
if __name__=="__main__":
    sock=sys.argv[1]; r=q(sock,{"op":"search","query":sys.argv[2],"k":3,"rerank":len(sys.argv)>3 and sys.argv[3]=="rr"})
    print(json.dumps({k:v for k,v in r.items() if k!="hits"}),); [print(" ",h["score"],h["media_type"],h["file_path"].split("/")[-1],h["timestamp_start"],h["speaker_id"]) for h in r.get("hits",[])]
