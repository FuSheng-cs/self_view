const assert=require('node:assert/strict');
const fs=require('node:fs');

const html=fs.readFileSync('web/index.html','utf8');
const overviewStart=html.indexOf('<section id="overview-view"');
const appsStart=html.indexOf('<section id="apps-view"');
assert.ok(overviewStart>=0&&appsStart>overviewStart,'overview/apps sections must exist');
const overview=html.slice(overviewStart,appsStart);
const apps=html.slice(appsStart,html.indexOf('<section id="places-view"',appsStart));
assert.equal(overview.includes('id="hourly-chart"'),false,'hourly distribution should be in applications');
assert.equal(overview.includes('id="activity-timeline"'),false,'phone activity should be in applications');
assert.match(apps,/id="hourly-chart"/,'applications should contain hourly distribution');
assert.match(apps,/id="activity-timeline"/,'applications should contain phone activity');
assert.match(html,/class="life-context"/,'overview should retain life context');
assert.ok(html.indexOf('class="life-context"')<html.indexOf('id="common-places-panel"'),'life context should precede common places on overview');

const app=fs.readFileSync('web/app.js','utf8');
const behavior=fs.readFileSync('web/behavior.js','utf8');
const diary=fs.readFileSync('web/diary.js','utf8');
assert.match(app,/if\(\$\('hourly-chart'\)\)/,'applications render hourly chart');
assert.match(behavior,/SelfViewDiary\.renderApps\(\)/,'applications render phone activity');
assert.match(diary,/renderApps:renderActivity/,'diary exposes application activity rendering');
console.log('Phone distribution and activity are scoped to the applications view');
