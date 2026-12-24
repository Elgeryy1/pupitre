p=$(ss -Hltnp 'sport = :80' | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -n 1)
[ -n "$p" ] && u=$(grep -o '[^/]*\.service' "/proc/$p/cgroup" | tail -n 1) && systemctl is-enabled -q "$u"
