#!/usr/bin/env bash
# Put the demo page together in site/: the page, the project's own SQL files, two months
# of fictional data, and PostgreSQL compiled for the browser. Needs vestige installed, and npm.
set -euo pipefail
cd "$(dirname "$0")/.."
PGLITE=0.6.4

rm -rf site
mkdir -p site/pglite
cp demo/index.html src/vestige/{schema,reconcile,track}.sql site/
vestige generate --out site/data/1
vestige generate --out site/data/2 --next-month
python -c "
import json, dataclasses
from vestige.reconcile import ISSUES
print(json.dumps({key: dataclasses.asdict(issue) for key, issue in ISSUES.items()}))
" > site/issues.json
archive=$(npm pack --silent --pack-destination site "@electric-sql/pglite@$PGLITE")
tar -xzf "site/$archive" -C site/pglite --strip-components=1 package/dist package/LICENSE
rm "site/$archive"
find site/pglite \( -name '*.map' -o -name '*.tar.gz' -o -name '*.cjs' -o -name '*.ts' -o -name '*.cts' \) -delete
echo "Built. To try it: python -m http.server -d site"
