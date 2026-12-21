"""Server-side admin CLI: python -m gateway.ctl pair|devices|revoke <id>   (run on home-server as the gateway user)"""
import os, sys
from .auth import Auth
a = Auth(os.environ.get('GW_DB', '/var/lib/mobile-gateway/gw.db'), open(os.environ['GW_SECRET_FILE'], 'rb').read().strip())
c = sys.argv[1] if len(sys.argv) > 1 else ''
if c == 'pair': print('Pairing code (valid 5 min, single use):', a.new_pairing_code())
elif c == 'devices':
    for d in a.devices(): print(d)
elif c == 'revoke': a.revoke(sys.argv[2]); print('revoked')
else: print(__doc__)
