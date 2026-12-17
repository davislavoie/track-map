// node tests/test_land.mjs : wording helpers of static/features/land.js
import assert from 'node:assert/strict';
const { opennessText, parkingText } = await import(process.argv[2] || '../static/features/land.js');
assert.equal(opennessText(null, 'Hardwood'), null);
assert.equal(opennessText(1, 'Open ground'), null);
assert.equal(opennessText(0.85, 'Hardwood'), 'Wide open trees');
assert.equal(opennessText(0.1, 'Softwood'), 'Thick');
assert.equal(opennessText(0.55, 'Hardwood', true), 'Probably open trees');
const d = m => `${m} m`;
assert.match(parkingText(null, d), /No plausible/);
assert.match(parkingText({ quality: 1, winter: 'likely', distance_m: 5 }, d), /Trailhead parking, 5 m away.*nobody has confirmed/);
assert.match(parkingText({ name: 'Notch lot', winter: 'yes', distance_m: 5 }, d), /Notch lot.*open in winter/);
console.log('ok');
