#!/usr/bin/env python3
"""Read-only NIC capability inventory. Never loads/attaches XDP or binds a NIC.

Driver-advertised feature bits are capabilities, not an active socket-mode
verification. Unknown/permission-denied is never converted to unsupported.
"""
import argparse
import json
from pathlib import Path
import re
import socket
import struct
import subprocess


def attributes(data):
    result={};offset=0
    while offset<len(data):
        if len(data)-offset<4:raise ValueError('short netlink attribute')
        length,kind=struct.unpack_from('=HH',data,offset)
        if length<4 or offset+length>len(data):raise ValueError('netlink attribute bound')
        result[kind&0x3fff]=data[offset+4:offset+length]
        offset+=(length+3)&~3
    return result


def attribute(kind,data):
    raw=struct.pack('=HH',len(data)+4,kind)+data
    return raw+bytes((-len(raw))%4)


def netdev_features(ifindex):
    with socket.socket(socket.AF_NETLINK,socket.SOCK_RAW,16) as sock:
        sock.settimeout(2);sock.bind((0,0));sequence=0
        def request(family,cmd,version,attrs):
            nonlocal sequence
            sequence+=1;payload=struct.pack('=BBH',cmd,version,0)+attrs
            sock.sendto(struct.pack('=IHHII',16+len(payload),family,1,sequence,0)+payload,(0,0))
            data,address=sock.recvfrom(65536)
            if address[0]!=0 or len(data)<20:raise ValueError('netlink peer/header')
            length,kind,flags,seq,pid=struct.unpack_from('=IHHII',data)
            if seq!=sequence or length<20 or length>len(data):raise ValueError('netlink length/sequence')
            if kind==2:
                error=struct.unpack_from('=i',data,16)[0]
                raise OSError(-error,'netdev query rejected')
            if kind!=family:raise ValueError('netlink family mismatch')
            return attributes(data[20:length])
        control=request(16,3,2,attribute(2,b'netdev\x00'))
        family=struct.unpack('=H',control[1])[0]
        attrs=request(family,1,1,attribute(1,struct.pack('=I',ifindex)))
        if struct.unpack('=I',attrs[1])[0]!=ifindex:raise ValueError('interface mismatch')
        feature=int.from_bytes(attrs[3],byteorder=__import__('sys').byteorder) if 3 in attrs else None
        metadata=int.from_bytes(attrs[5],byteorder=__import__('sys').byteorder) if 5 in attrs else None
        return dict(status='ADVERTISED',xdp_features=feature,
                    native_xdp_basic=bool(feature&1) if feature is not None else None,
                    native_xdp_redirect=bool(feature&2) if feature is not None else None,
                    af_xdp_zero_copy=bool(feature&8) if feature is not None else None,
                    xdp_rx_hardware_timestamp=bool(metadata&1) if metadata is not None else None,
                    scope='Read-only kernel netdev DEV_GET. No attachment or AF_XDP bind attempted.')


def inspect(iface):
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}',iface):raise ValueError('invalid interface')
    path=Path('/sys/class/net')/iface
    if not path.is_dir():raise ValueError('interface does not exist')
    driver=path/'device/driver'
    result=dict(interface=iface,driver=driver.resolve().name if driver.exists() else None,
                rx_queues=len(list((path/'queues').glob('rx-*'))),tx_queues=len(list((path/'queues').glob('tx-*'))),
                active_zero_copy='NOT TESTED: verify XDP_OPTIONS on a bound socket',
                generic_copy='Kernel fallback available in principle; this inventory does not bind or verify delivery',
                changes_made=False)
    try:result['netdev']=netdev_features(int((path/'ifindex').read_text()))
    except (OSError,ValueError,KeyError,struct.error) as error:result['netdev']=dict(status='UNKNOWN',error=str(error))
    result['ethtool']={}
    for name,flag in (('driver','-i'),('timestamps','-T'),('channels','-l')):
        try:
            command=subprocess.run(['ethtool',flag,iface],capture_output=True,text=True,timeout=5)
            result['ethtool'][name]=dict(exit_code=command.returncode,stdout=command.stdout,stderr=command.stderr)
        except (OSError,subprocess.TimeoutExpired) as error:result['ethtool'][name]=dict(error=str(error))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interface',default='enp2s0')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args();result=inspect(args.interface)
    text=json.dumps(result,indent=2)+'\n'
    if args.output:
        with args.output.open('x') as stream:stream.write(text)
    print(text,end='')


if __name__=='__main__':main()
