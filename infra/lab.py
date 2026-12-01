"""Independent DNS, TCP and write probes; NLB target reconciliation."""
import datetime
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid

DIRECT = os.environ["DIRECT_HOST"]
NLB = os.environ["NLB_HOST"]
TG = os.environ["TARGET_GROUP"]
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
        try:
            ips = dns(host)
            peer = write_probe(host, label)
            log(event="INDEPENDENT_PROBE", endpoint=label, dns=ips, peer=peer, status="OK")
        except Exception as exc:
            log(event="INDEPENDENT_PROBE", endpoint=label, status="FAIL", error=str(exc))
        time.sleep(1)

def aws(*args):
    result = subprocess.run(["aws", "elbv2", *args, "--output", "json", "--no-cli-pager", "--cli-connect-timeout", "3", "--cli-read-timeout", "5"],
                            check=True, capture_output=True, text=True, timeout=20)
    return json.loads(result.stdout) if result.stdout.strip() else {}

def reconcile():
    while True:
        try:
            # A fresh SET/GET on the resolved primary IP confirms it is writable.
            ips = dns(DIRECT)
            if len(ips) != 1:
                raise RuntimeError("Expected one primary IPv4 address: " + repr(ips))
            ip = ips[0]
            write_probe(ip, "router")
            targets = aws("describe-target-health", "--target-group-arn", TG)["TargetHealthDescriptions"]
            current = {t["Target"]["Id"]: t["TargetHealth"]["State"] for t in targets}
            if ip not in current or current[ip] == "draining":
                aws("register-targets", "--target-group-arn", TG, "--targets", "Id=" + ip + ",Port=6379")
                log(event="REGISTER", ip=ip)
            for stale, state in current.items():
                if stale != ip and state != "draining":
                    aws("deregister-targets", "--target-group-arn", TG, "--targets", "Id=" + stale + ",Port=6379")
                    log(event="DEREGISTER", ip=stale)
            log(event="NLB_TARGET_STATE", desired=ip, targets=current)
        except Exception as exc:
            log(event="ROUTER_ERROR", error=str(exc))
        time.sleep(5)

if __name__ == "__main__":
    if sys.argv[1] == "router":
        reconcile()
    elif sys.argv[1] == "probe":
        for host, label in [(DIRECT, "direct"), (NLB, "nlb")]:
            threading.Thread(target=probe_forever, args=(host, label)).start()
    elif sys.argv[1] == "ready":
        # Only used before starting Java, never during failover.
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                for host, label in [(DIRECT, "direct"), (NLB, "nlb")]:
                    write_probe(host, "ready-" + label)
                sys.exit(0)
            except Exception as exc:
                log(event="WAIT_READY", error=str(exc))
                time.sleep(5)
        sys.exit("Endpoints not ready")
    else:
        sys.exit("Expected router, probe or ready")
