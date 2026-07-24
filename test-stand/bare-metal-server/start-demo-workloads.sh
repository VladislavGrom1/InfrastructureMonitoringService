#!/bin/sh
set -e

docker run -d --name web1 --restart unless-stopped nginx:alpine
docker run -d --name web2 --restart unless-stopped nginx:alpine

docker run -d --name traffic-gen --restart unless-stopped alpine:latest sh -c "
  apk add --no-cache curl >/dev/null 2>&1;
  while true; do
    curl -s http://web1 >/dev/null;
    curl -s http://web2 >/dev/null;
    sleep 1;
  done"

docker run -d --name load-gen --restart unless-stopped alpine:latest sh -c "
  apk add --no-cache stress-ng bc >/dev/null 2>&1;
  i=0;
  while true; do
    load=\$(echo \"50 + 40 * s(\$i * 0.26)\" | bc -l | cut -d. -f1);
    [ -z \"\$load\" ] && load=50;
    [ \"\$load\" -lt 5 ] 2>/dev/null && load=5;
    [ \"\$load\" -gt 95 ] 2>/dev/null && load=95;
    stress-ng --cpu 1 --cpu-load \"\$load\" --timeout 6s >/dev/null 2>&1;
    size=\$(( (\$i % 5 + 1) * 20 ));
    dd if=/dev/zero of=/tmp/loadfile bs=1M count=\$size >/dev/null 2>&1;
    sleep 4;
    rm -f /tmp/loadfile;
    i=\$((i+1));
  done"
