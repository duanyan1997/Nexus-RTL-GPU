"""Bind this project's Windows SSH connection to the campus WLAN socket."""

import argparse
from ipaddress import IPv4Address
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from threading import Thread


CAMPUS_ADDRESS = os.environ.get('NEXUS_CAMPUS_HOST','nexus-campus')


def proxy_option(address):
    source = str(IPv4Address(address))
    index = subprocess.check_output([
        'powershell', '-NoProfile', '-Command',
        f"Get-NetIPAddress -InterfaceAlias WLAN -AddressFamily IPv4 -IPAddress '{source}' | "
        'Select-Object -ExpandProperty InterfaceIndex',
    ], text=True).strip()
    if not index.isascii() or not index.isdecimal():
        raise ValueError('expected one campus WLAN interface for the source address')
    command = subprocess.list2cmdline([
        sys.executable, '-u', '-B', str(Path(__file__).resolve()), source, index, '%h', '%p',
    ])
    return 'ProxyCommand=' + command


def relay(source, interface, host, port):
    if sys.platform != 'win32' or host != CAMPUS_ADDRESS or port != 22:
        raise ValueError('this relay is only for campus SSH from Windows')
    import msvcrt
    msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
    msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(12)
        option = getattr(socket, 'IP_UNICAST_IF', 31)
        connection.setsockopt(socket.IPPROTO_IP, option, struct.pack('!I', interface))
        connection.bind((str(IPv4Address(source)), 0))
        connection.connect((host, port))
        connection.settimeout(None)

        def forward_stdin():
            try:
                while data := os.read(sys.stdin.fileno(), 65536):
                    connection.sendall(data)
                connection.shutdown(socket.SHUT_WR)
            except OSError:
                connection.close()

        Thread(target=forward_stdin, daemon=True).start()
        while data := connection.recv(65536):
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('interface', type=int)
    parser.add_argument('host')
    parser.add_argument('port', type=int)
    args = parser.parse_args()
    try:
        relay(args.source, args.interface, args.host, args.port)
    except OSError as error:
        print(f'campus WLAN transport: {error}', file=sys.stderr)
        sys.exit(1)
