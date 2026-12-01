"""Independent direct endpoint DNS, TCP and write probe."""
import datetime
import json
import os
import socket
import sys
import time
import uuid

DIRECT = os.environ["DIRECT_HOST"]
PORT = 6379

def log(**fields):
    print(json.dumps({"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(), **fields}), flush=True)

def dns(host):
    return sorted({item[4][0] for item in socket.getaddrinfo(host, PORT, socket.AF_INET, socket.SOCK_STREAM)})

def cmd(sock, reader, *args):
    payload = b"*%d\r\n" % len(args)
    for arg in args:
        arg = str(arg).encode()
        payload += b"$%d\r\n" % len(arg) + arg + b"\r\n"
    sock.sendall(payload)
    line = reader.readline()
    if not line or line.startswith(b"-"):
        raise RuntimeError(line.decode(errors="replace").strip() or "EOF")
    if line.startswith(b"+"):
        return line[1:-2].decode()
    if line.startswith(b"$"):
        size = int(line[1:-2])
        if size < 0:
            return None
        result = reader.read(size + 2)
        return result[:-2].decode()
    raise RuntimeError("Unexpected RESP: " + repr(line))

def write_probe(host, label):
    value = uuid.uuid4().hex
    with socket.create_connection((host, PORT), timeout=2) as sock:
        sock.settimeout(2)
        with sock.makefile("rb") as reader:
            key = "failover-lab:independent:" + label
            if cmd(sock, reader, "SET", key, value, "EX", 600) != "OK":
                raise RuntimeError("SET not OK")
            if cmd(sock, reader, "GET", key) != value:
                raise RuntimeError("GET mismatch")
        return sock.getpeername()[0]

def probe_forever(host, label):
    while True:
        ips = []
        try:
            ips = dns(host)
            peer = write_probe(host, label)
            log(event="INDEPENDENT_PROBE", endpoint=label, dns=ips, peer=peer, status="OK")
        except Exception as exc:
            log(event="INDEPENDENT_PROBE", endpoint=label, dns=ips, status="FAIL", error=str(exc))
        time.sleep(1)

if __name__ == "__main__":
    if sys.argv[1] == "probe":
        probe_forever(DIRECT, "direct")
    elif sys.argv[1] == "ready":
        # Only used before starting Java, never during failover.
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                write_probe(DIRECT, "ready-direct")
                sys.exit(0)
            except Exception as exc:
                log(event="WAIT_READY", error=str(exc))
                time.sleep(5)
        sys.exit("Primary endpoint not ready")
    else:
        sys.exit("Expected probe or ready")
