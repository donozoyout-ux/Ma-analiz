const aliases = [
  ["FC Bayern München", "Bayern München", "Bayern Munich"],
  ["Borussia Mönchengladbach", "Bor. Mönchengladbach", "Borussia M'gladbach"],
  ["1. FSV Mainz 05", "FSV Mainz 05", "Mainz 05"],
  ["1. FC Union Berlin", "Union Berlin"], ["1. FC Köln", "FC Köln"],
  ["1. FC Heidenheim 1846", "1. FC Heidenheim", "FC Heidenheim"],
  ["SV Werder Bremen", "Werder Bremen"], ["TSG 1899 Hoffenheim", "TSG Hoffenheim"],
  ["VfB Stuttgart", "VfB Stuttgart 1893"], ["Bayer 04 Leverkusen", "Bayer Leverkusen"],
  ["Hamburger SV", "Hamburg SV"], ["FC St. Pauli", "FC St Pauli", "St. Pauli"],
];
const nameKey=(value:string)=>value.normalize("NFKD").toLowerCase().replace(/ß/g,"ss").replace(/[^a-z0-9]/g,"");
const bundesliga = new Map(aliases.flatMap(group => group.map(name => [nameKey(name),nameKey(group[0])] as const)));
export function fixtureKey(league:string, day:string, home:string, away:string) {
  const key=(value:string)=>league==="de.bl1"?bundesliga.get(nameKey(value))??nameKey(value):nameKey(value);
  return JSON.stringify([league,day,key(home),key(away)]);
}

export function fixtureSeason(day:string) {
  const year=Number(day.slice(0,4))-(Number(day.slice(5,7))<7?1:0);
  return `${year}-${year+1}`;
}
