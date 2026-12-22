// SPDX-License-Identifier: AGPL-3.0-only
// Translates sample app text with web/app.html's own tr() and dictionary, and checks the result,
// so a broad pattern can't swallow a sentence it wasn't meant for. Run: node scripts/i18n_samples.cjs
const fs = require("fs");
const path = require("path");
const html = fs.readFileSync(path.join(__dirname, "..", "web", "app.html"), "utf8");
const data = JSON.parse(html.split('<script type="application/json" id="es-data">\n')[1].split("\n</script>")[0]);
const src = html.slice(html.indexOf("function trCore"), html.indexOf("function ask("));
const I18N = { es: data }, PATTERNS = { es: data.patterns.map(([re, out]) => [new RegExp(re), out]) };
let LANG = "es";
eval(src);
const SAMPLES = [
  ["Your car hasn't moved for 5 min. Everything OK?", "Tu auto no se ha movido en 5 min. ¿Todo bien?"],
  ["Leave through Sample door C-1 on the arrivals level", "Sal por la puerta de ejemplo C-1 en el nivel de llegadas"],
  ["Meet at Sample rideshare zone C · Sample door C-1 (sample)", "Punto de encuentro: zona de ejemplo C · Puerta de ejemplo C-1 (ejemplo)"],
  ["Your driver sees these. They don't change the price.", "Tu conductor ve esto. No cambia el precio."],
  ["You tipped $12 + $0.60 card cost. Your driver gets all of it.", "Diste $12 de propina + $0.60 de costo de tarjeta. Tu conductor recibe todo."],
  ["You tipped $10. Give it to your driver with the fare.", "Diste $10 de propina. Dásela a tu conductor junto con la tarifa."],
  ["Tip from the rider: $16. Paid with the fare; all of it is yours.", "Propina del pasajero: $16. Se paga con la tarifa; es toda tuya."],
  ["Driver keeps all $72.07 (the suggested fare). Costs passed through at cost $5.56: trip insurance $3.00, card $2.56.",
   "El conductor se queda con los $72.07 completos (la tarifa sugerida). Costos sin margen, $5.56: seguro del viaje $3.00, tarjeta $2.56."],
  ["Driver: Driver A · sedan · 45.0 mi", "Conductor: Conductor A · sedán · 45.0 mi"],
  ["1 offer so far. Each driver set their own price.", "1 oferta hasta ahora. Cada conductor puso su propio precio."],
  ["About 6 min to your pickup · 2.9 mi · updated 3s ago · test route",
   "Unos 6 min a tu punto de recogida · 2.9 mi · actualizado hace 3 s · ruta de prueba"],
  ["Book a ride", "Reserva un viaje"],
  ["Share and pay $62.20 instead of $77.75 (save 20%, adds up to 10 min).", "Comparte y paga $62.20 en vez de $77.75 (ahorra 20%, suma hasta 10 min)."],
  ["Matched! You're sharing with 1 other rider for $62.20.", "¡Listo! Compartes con otro pasajero por $62.20."],
  ["Shared trip · pick up 1st of 2 · each rider has their own PIN", "Viaje compartido · recoge al 1.º de 2 · cada pasajero tiene su propio PIN"],
  ["Katy → IAH", "Katy → IAH"],
  ["Empty car leaving IAH for Katy · save 20%", "Auto vacío saliendo de IAH hacia Katy · ahorra 20%"],
  ["About $64.70 instead of $79.10. Pickup from 2:20 PM, until 2:45 PM.", "Unos $64.70 en lugar de $79.10. Recogida desde las 2:20 PM, hasta las 2:45 PM."],
  ["Flash discount · save 30%", "Descuento relámpago · ahorra 30%"],
  ["20% off", "20% menos"],
  ["2 offers sent to riders.", "2 ofertas enviadas a pasajeros."],
  ["Sedan · 4 seats", "Sedán · 4 asientos"],
  ["Book now · $91.77", "Reservar ahora · $91.77"],
  ["About 39.8 mi · 74 min · Katy → IAH", "Unas 39.8 mi · 74 min · Katy → IAH"],
  ["$83.97 fare − $13.50 car costs for 45.0 mi at 30¢/mi (your setting in Earnings) − $4.50 in-app fee",
   "tarifa $83.97 − $13.50 de costos del auto por 45.0 mi a 30¢/mi (tu ajuste en Ganancias) − $4.50 de cargo de la app"],
  ["about $52.10 per hour", "unos $52.10 por hora"],
  ["Driver keeps 95% of the fare · $52.25", "El conductor se queda con el 95% de la tarifa · $52.25"],
  ["Driver keeps the whole fare · $55.00", "El conductor se queda con toda la tarifa · $55.00"],
  ["★ 4.8 · 12 ratings", "★ 4.8 · 12 calificaciones"],
  ["About 45.0 mi · 60 min drive", "Unas 45.0 mi · 60 min de manejo"],
  ["UA 1420 · arrives 6:15 AM", "UA 1420 · llega 6:15 AM"],
];
let bad = 0;
for (const [en, es] of SAMPLES) {
  const got = tr(en);
  if (got !== es) { bad++; console.log("MISMATCH\n  en:  " + en + "\n  got: " + got + "\n  want:" + es); }
}
console.log(bad ? bad + " sample(s) wrong" : "PASS: " + SAMPLES.length + " samples");
process.exit(bad ? 1 : 0);
