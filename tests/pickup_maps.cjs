// SPDX-License-Identifier: AGPL-3.0-only
// node tests/pickup_maps.cjs — run the actual desktop handlers with a minimal DOM.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync(__dirname + "/../web/app.html", "utf8");
const script = html.split("<script>")[1].split("</script>")[0];
new (require("node:vm").Script)(script);
function part(a,b) {
  const start = script.indexOf(a), end = script.indexOf(b,start);
  assert(start>=0 && end>start, a);
  return script.slice(start,end);
}
class Node {
  constructor(tag) { this.tag=tag; this.children=[]; this.attrs={}; this.isConnected=true; }
  setAttribute(k,v) { this.attrs[k]=v; if(k==="value") this.value=v; }
  addEventListener(k,v) { this[k]=v; }
  append(...nodes) { this.children.push(...nodes); }
  get firstChild() { return this.children[0]; }
  replaceChildren(...nodes) { this.children=nodes; }
}
const document = {hidden:false,createElement:t=>new Node(t),createElementNS:(_,t)=>new Node(t),createTextNode:textContent=>({textContent})};
const code = [
  part("function h(tag","function money("),part("function ends(","function needs("),
  part("const APPROACH_MS","function stopShare("),part("const pendingPoints","function refreshPoints("),
  part("const AIRPORT_POINTS","async function loadRecentPoints"),part("function placeField","// A simple car")
].join("\n");
async function run(pilot) {
  const alerts=[], calls=[];
  let gps, respond;
  const env = {PILOT:pilot, document, Node, state:{}, role:()=>"rider",me:()=>"rider-a",api:async()=>gps,
    fetch:async path=>{calls.push(path);return {ok:true,headers:{get:()=>"application/json"},json:async()=>respond};},
    tr:x=>x,tilesOn:()=>false,toast:t=>alerts.push(t),render(){},setTimeout(){},clearTimeout(){},
    TRANSLATED_ATTRS:new Set(),AIRPORT_NAMES:{},POINTS:{Katy:[29.7858,-95.8244]}};
  const {placeField,tripTracking,tripCoordinates}=Function(...Object.keys(env),code+"\nreturn {placeField,tripTracking,tripCoordinates}")( ...Object.values(env));
  const w={};
  const [row,list]=placeField(w,"pickup","Pickup","Type").children[1].children;
  const [field,find]=row.children;
  field.value="123 Test Ln, Katy TX 77494";
  field.input();
  respond={features:[]};
  await find.click();
  assert.match(list.firstChild.firstChild.textContent,/No exact match/);
  respond={features:[{address_match:true,properties:{street:"Test Lane",housenumber:"123",postcode:"77494"},geometry:{coordinates:[-95.82,29.77]}}]};
  field.keydown({key:"Enter",preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  list.firstChild.click();
  assert.equal(w.pickup.label,"123 Test Lane, 77494");
  assert.equal(calls.length,2);
  const r={id:"trip",driver:"driver-a",status:"ASSIGNED",direction:"CITY",zone:"Katy",destination_zone:"Katy",
    pickup_point:w.pickup,dropoff_point:{lat:29.78,lon:-95.8,label:"Test store"},
    driver_stage:"EN_ROUTE",driver_stage_at:new Date().toISOString()};
  assert.deepEqual(tripCoordinates(r),[[29.77,-95.82],[29.78,-95.8]]);
  const read=async()=>{
    const panel=tripTracking(r);
    if(panel.refreshPoint) await panel.refreshPoint();
    return panel.children[1]?.firstChild?.textContent || "";
  };
  gps={fresh_for_ms:20000,peer_age_seconds:1,peer_location:{lat:29.799,lon:-95.82,accuracy_m:20}};
  assert.match(await read(),/arriving in 6 min/);
  gps.peer_location.lat=29.795;
  r.driver_stage_at=new Date(Date.now()-61000).toISOString();
  assert.match(await read(),/arriving in 5 min/);
  await read();
  assert.equal(alerts.length,1);
  if(pilot) {
    gps.peer_location.accuracy_m=600;
    assert.match(await read(),/ETA unavailable/);
    gps.peer_location.accuracy_m=15;
    gps.fresh_for_ms=0;
    assert.match(await read(),/ETA unavailable/);
    gps.fresh_for_ms=20000;
  }
  r.driver_stage="ARRIVED";
  assert.doesNotMatch(await read(),/arriving in/);
  r.driver_stage="EN_ROUTE";
  r.pickup_change_pending=true;
  assert.doesNotMatch(await read(),/arriving in/);
}
run(false).then(()=>run(true)).then(()=>console.log("Demo and pilot pickup checks passed"));
