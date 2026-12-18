// SPDX-License-Identifier: AGPL-3.0-only
// Framework-free regression of real frontend functions with a DOM stub.
// Not a browser, screenshot, screen-reader or layout test.
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict'),cp=require('node:child_process');
const raw=fs.readFileSync('web/community.html','utf8');
let source=raw.split('<script>')[1].split('</script>')[0];
source=source.slice(0,source.indexOf("by('actor').addEventListener"));
class Node {
 constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value='';this.attributes={};this.className=''}
 append(...items){this.children.push(...items)}
 addEventListener(type,fn){this.listener=fn}
 setAttribute(k,v){this.attributes[k]=v}
 setCustomValidity(value){this.validationMessage=value}
 focus(){this.focused=true}
}
const ids={pickup:new Node('input'),vehicle:new Node('select'),seats:new Node('input'),bags:new Node('input')};
ids.vehicle.value='SEDAN';ids.seats.value='4';ids.bags.value='4';
const dom={getElementById:id=>ids[id]||(ids[id]=new Node('div')),createElement:tag=>new Node(tag),body:{dataset:{pilot:'true'}}};
let ctx=vm.createContext({document:dom,console,Date,Intl,crypto:require('crypto').webcrypto,TextEncoder,requestAnimationFrame:fn=>fn()});
vm.runInContext(source,ctx);
const flatten=n=>[n,...n.children.flatMap(flatten)];
(async()=>{
  ctx.box=new Node('div');
  await vm.runInContext(`(async()=>{session={id:'reviewer-test-uuid',role:'reviewer'};api=async()=>[{id:'test-case',category:'IDENTITY_MISMATCH',status:'OPEN',created_at:new Date().toISOString(),reporter_role:'passenger',version:1}];await showCases(box,actor());updateCaps()})()`,ctx);
  let labels=flatten(ctx.box).map(n=>n.textContent);
  assert.ok(labels.includes('Safety case desk'));assert.ok(labels.includes('Acknowledge report'));
  ctx.box=new Node('div');await vm.runInContext(`(async()=>{session={id:'reviewer-test-uuid',role:'passenger'};await showCases(box,actor())})()`,ctx);
  assert.ok(!flatten(ctx.box).map(n=>n.textContent).includes('Acknowledge report'));
  const backend=JSON.parse(cp.execFileSync('python',['-c','import json;from backend.community_experience import CAPACITY;print(json.dumps(CAPACITY))'],{encoding:'utf8'}));
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(vehicleCaps)',ctx)),backend);
  assert.equal(ids.bags.max,2);
  ids.vehicle.value='XL';ids.seats.value='4';ids.wheelchair.value='true';
  vm.runInContext('updateCaps()',ctx);assert.equal(ids.bags.max,3);assert.equal(ids.seats.max,5);
  ids.vehicle.value='SEDAN';vm.runInContext('updateCaps()',ctx);assert.ok(ids.wheelchair.validationMessage);
  // bookingKey is async (SHA-256 digest of the booking); compare the replay keys it returns.
  const keys=JSON.parse(await vm.runInContext(`(async()=>{let a=(await bookingKey({seats:2})).key,b=(await bookingKey({seats:2})).key,c=(await bookingKey({seats:3})).key;session={id:'new-rider',role:'passenger'};let d=(await bookingKey({seats:3})).key;return JSON.stringify([a,b,c,d])})()`,ctx));
  assert.equal(keys[0],keys[1]);assert.notEqual(keys[1],keys[2]);assert.notEqual(keys[2],keys[3]);
  vm.runInContext("requestMessage('test failure',true)",ctx);assert.equal(ids.requestMessage.textContent,'test failure');assert.equal(ids.requestMessage.focused,true);
  vm.runInContext('updatePickupHint();updateOptionalFields()',ctx);
  assert.ok(ids.houstonPickup.textContent.includes('Houston pickup:'));
  assert.equal(ids.preferencePolicy.disabled,true);assert.equal(ids.minutes1.disabled,true);
  assert.ok(raw.includes('<details id="optionalPreferences">'));assert.ok(raw.includes("window.confirm('Cancel this ride?"));
  const sample={id:'case-123456',ride_id:'ride-123456',kind:'LOST_ITEM',status:'OPEN',created_at:new Date().toISOString(),updated_at:new Date().toISOString(),version:1,access:'COUNTERPART',shared:true,share_until:new Date(Date.now()+3600000).toISOString(),item_category:'BAG',response:null};
  ctx.sample=sample;ctx.box=new Node('div');
  vm.runInContext("session={id:'driver-test',role:'driver'};supportPanel(box,[sample],[])",ctx);
  labels=flatten(ctx.box).map(n=>n.textContent);
  assert.ok(labels.includes('Send item response'));assert.ok(!labels.includes('Acknowledge support case'));assert.ok(!labels.includes('Withdraw case'));
  ctx.box=new Node('div');vm.runInContext("session={id:'review-test',role:'reviewer'};supportPanel(box,[{...sample,access:'REVIEWER'}],[])",ctx);
  labels=flatten(ctx.box).map(n=>n.textContent);assert.ok(labels.includes('Acknowledge support case'));assert.ok(!labels.includes('Send item response'));
  ctx.box=new Node('div');vm.runInContext("session={id:'rider-test',role:'passenger'};supportPanel(box,[{...sample,access:'REPORTER'}],[])",ctx);
  labels=flatten(ctx.box).map(n=>n.textContent);assert.ok(labels.includes('Stop sharing item'));assert.ok(labels.includes('Withdraw case'));assert.ok(!labels.includes('Send item response'));
  console.log('PASS: actual frontend role controls, capacity table parity and equipment validation, request retry key, inline error, Houston time, optional controls, cancellation confirmation, and support role controls. DOM stub, not rendered UI.');
})().catch(e=>{console.error(e);process.exitCode=1});
