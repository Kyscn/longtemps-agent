import sys
def block(event,args):
    if event=="socket.connect" and args[1][0] in ("127.0.0.1","::1"):return
    if event=="socket.getaddrinfo" and args[0] in ("127.0.0.1","::1","localhost"):return
    if event in ("socket.connect","socket.getaddrinfo","socket.sendto"):raise OSError("offline")
sys.addaudithook(block)
