
import sqlite3, shutil, subprocess
shutil.copy('/home/phishy/jellyfin-native/config/data/jellyfin.db', '/tmp/jellyfin_scan.db')
db = sqlite3.connect('/tmp/jellyfin_scan.db')
cur = db.cursor()
cur.execute("SELECT AccessToken FROM ApiKeys WHERE Name='Data'")
key = cur.fetchone()[0]
r = subprocess.run(['curl', '-s', '-o', '/tmp/scan_out.txt', '-w', '%{http_code}',
    '-X', 'POST', 'http://localhost:8096/Library/Refresh',
    '-H', 'Authorization: MediaBrowser Token="' + key + '"'],
    capture_output=True, text=True)
print('scan POST http:', r.stdout.strip())
