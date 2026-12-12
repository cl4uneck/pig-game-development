const path = process.argv[2], mod = process.argv[3];
const v = require(mod);
const fs = require('fs');
v.validateBytes(new Uint8Array(fs.readFileSync(path))).then(r => {
  console.log(JSON.stringify({errors: r.issues.numErrors, warnings: r.issues.numWarnings, generator: r.info && r.info.generator}));
  process.exit(r.issues.numErrors ? 1 : 0);
}).catch(e => { console.error(e); process.exit(2); });
