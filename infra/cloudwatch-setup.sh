#!/bin/bash
set -euo pipefail
# Runs as root through SSM. Never modify or restart the Java probe units.
cloud-init status --wait
dnf install -y amazon-cloudwatch-agent
install -d -m 0750 /var/log/valkey-lab /var/lib/valkey-journal-export
cat > /usr/local/sbin/valkey-journal-export <<'EOF'
#!/bin/bash
set -euo pipefail
case "$1" in before-direct|after-direct|independent) ;; *) exit 2 ;; esac
unit="valkey-$1.service"
cursor="/var/lib/valkey-journal-export/$1.cursor"
out="/var/log/valkey-lab/$1.log"
umask 027
while true; do
  # A saved cursor avoids replaying the entire journal on service restart.
  journalctl --no-pager --quiet --output=cat --unit="$unit" --cursor-file="$cursor" >> "$out"
  sleep 2
done
EOF
chmod 0755 /usr/local/sbin/valkey-journal-export
cat > /etc/systemd/system/valkey-journal-export@.service <<'EOF'
[Unit]
Description=Export Valkey probe journal for CloudWatch (%i)
After=network-online.target
[Service]
Type=simple
ExecStart=/usr/local/sbin/valkey-journal-export %i
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
EOF
for name in before-direct after-direct independent; do
  touch "/var/log/valkey-lab/$name.log"
  chmod 0640 "/var/log/valkey-lab/$name.log"
done
systemctl daemon-reload
systemctl enable --now valkey-journal-export@before-direct valkey-journal-export@after-direct valkey-journal-export@independent
cat > /opt/aws/amazon-cloudwatch-agent/etc/valkey-probes.json <<'EOF'
{
  "agent": { "run_as_user": "root" },
  "logs": {
    "force_flush_interval": 5,
    "logs_collected": {
      "files": {
        "collect_list": [
          {"file_path":"/var/log/valkey-lab/before-direct.log","log_group_name":"/valkey-failover-lab/probes","log_stream_name":"{instance_id}/before-direct"},
          {"file_path":"/var/log/valkey-lab/after-direct.log","log_group_name":"/valkey-failover-lab/probes","log_stream_name":"{instance_id}/after-direct"},
          {"file_path":"/var/log/valkey-lab/independent.log","log_group_name":"/valkey-failover-lab/probes","log_stream_name":"{instance_id}/independent"}
        ]
      }
    }
  }
}
EOF
/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -s -c file:/opt/aws/amazon-cloudwatch-agent/etc/valkey-probes.json
systemctl is-active amazon-cloudwatch-agent valkey-journal-export@before-direct valkey-journal-export@after-direct valkey-journal-export@independent
