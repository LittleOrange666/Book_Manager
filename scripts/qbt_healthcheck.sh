if [ ! -f /tmp/healthcheck_passed ]; then
  # A successful login sets a session cookie (SID before qBittorrent 5.x, QBT_SID_<port> since). The body is
  # "Ok." before qBittorrent 5.2 and empty (204) since, so the cookie is the check that works on both.
  rm -f /tmp/cookie.txt
  if curl -fs -c /tmp/cookie.txt \
      -d "username=${QBITTORRENT_USER}&password=${QBITTORRENT_PASS}" \
      http://localhost:8082/api/v2/auth/login >/dev/null \
      && grep -q "SID" /tmp/cookie.txt; then
    touch /tmp/healthcheck_passed
    curl -fs -X POST -b /tmp/cookie.txt http://localhost:8082/api/v2/auth/logout >/dev/null
    rm -f /tmp/cookie.txt
    exit 0
  else
    rm -f /tmp/cookie.txt
    exit 1
  fi
else
  curl -fs http://localhost:8082/ >/dev/null || exit 1
fi
