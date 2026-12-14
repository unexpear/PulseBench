# SPDX-License-Identifier: GPL-3.0-or-later
"""Local OpenRGB SDK v2 profile list and profile load only."""
import socket,struct,time

def packet(sock,kind,data=b''):
    sock.sendall(struct.pack('<4sIII',b'ORGB',0,kind,len(data))+data)

def receive(sock,kind):
    deadline=time.monotonic()+2
    def read(n):
        buf=bytearray()
        while len(buf)<n:
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError
            sock.settimeout(min(left,1))
            piece=sock.recv(n-len(buf))
            if not piece:raise ValueError('OpenRGB connection closed.')
            buf.extend(piece)
        return bytes(buf)
    magic,device,op,size=struct.unpack('<4sIII',read(16))
    if magic!=b'ORGB' or device or op!=kind or size>262144:raise ValueError('Unexpected SDK packet.')
    return read(size)

def profiles(data):
    if len(data)<6:raise ValueError('Missing profile list.')
    size,count=struct.unpack_from('<IH',data)
    if size!=len(data) or count>1024:raise ValueError('Invalid profile list.')
    pos=6;names=[]
    for _ in range(count):
        if pos+2>size:raise ValueError('Truncated profile list.')
        n,=struct.unpack_from('<H',data,pos)
        pos+=2
        if not 1<n<=512 or pos+n>size or data[pos+n-1]!=0:raise ValueError('Invalid profile.')
        name=data[pos:pos+n-1].decode('utf-8')
        pos+=n
        if name.isprintable() and not any(x in name for x in ('/','\\','..')):names.append(name)
    if pos!=size:raise ValueError('Invalid profile list size.')
    return names

def sdk(profile=None,allowed=lambda:False):
    with socket.create_connection(('127.0.0.1',6742),timeout=1) as sock:
        packet(sock,40,struct.pack('<I',2))
        version=receive(sock,40)
        if len(version)!=4 or struct.unpack('<I',version)[0]<2:raise ValueError('OpenRGB SDK v2 required.')
        packet(sock,50,b'PulseBench\0')
        packet(sock,150)
        names=profiles(receive(sock,150))
        if profile is not None:
            if profile not in names or not allowed():raise ValueError('Lighting cancelled or profile unavailable.')
            packet(sock,152,profile.encode()+b'\0')
            # A following list response confirms the server processed the stream.
            packet(sock,150)
            profiles(receive(sock,150))
        return names

