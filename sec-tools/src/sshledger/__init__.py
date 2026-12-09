"""sshledger (sec-tools): the history of the SSH attacks sshguard blocks on this host.

Modules:
  db         the SQLite database (schema, paths, connections)
  journal    incremental import of the sshguard and sshd journal
  geo        offline geolocation (DB-IP Lite)
  abuseipdb  AbuseIPDB checks and reports
  textreport the plain-text report (sshledger show)
  cli        the sshledger command line
"""

# set by the launcher (src/bin/sshledger): the package's version
VERSION = "unknown"
