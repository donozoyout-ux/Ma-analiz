/** Descriptive statistics only. Never modifies the archived prediction or its probabilities. */
type Metric = {average:number|null; sample_size:number};
type Sample = {form:{matches:number; wins?:number; form?:string[]}; metrics:Record<string,Metric>};
type Team = {name:string; samples:Record<string,Sample>};
type Input = {teams:Team[]; analysis?:{elo:number[]} | null};
export type Insight = {title:string; text:string; tone:"neutral"|"positive"|"warning"};
const fmt = (n:number) => n.toLocaleString("tr-TR",{maximumFractionDigits:2});
const valid = (n:unknown):n is number => typeof n==="number" && Number.isFinite(n) && n>=0;
function metric(sample:Sample|undefined, key:string):Metric|null {
  const m=sample?.metrics[key];
  return m && valid(m.average) && Number.isInteger(m.sample_size) && m.sample_size>=5 && m.sample_size<=(sample?.form.matches??0) ? m : null;
}
function form(sample:Sample|undefined) {
  const n=sample?.form.matches, wins=sample?.form.wins;
  return typeof n==="number" && Number.isInteger(n) && n>=5 && typeof wins==="number" && Number.isInteger(wins) && wins>=0 && wins<=n ? {n,wins}:null;
}
const row=(title:string,text:string,tone:Insight["tone"]="neutral"):Insight=>({title,text,tone});
export function buildInsights(input:Input, loading=false):Insight[] {
  if(input.teams.length!==2) return [];
  const [home,away]=input.teams;
  const out:Insight[]=[];
  for(const [i,t] of input.teams.entries()){
    const recent=t.samples["all-5"], long=t.samples["all-20"], venue=t.samples[i===0?"home-10":"away-10"];
    const f=form(recent), g=metric(recent,"Atılan gol"), a=metric(recent,"Yenilen gol");
    if(f && g && a) out.push(row(t.name+" · Güncel form", "Son "+f.n+" maçta "+f.wins+" galibiyet; maç başına "+fmt(g.average!)+" gol attı, "+fmt(a.average!)+" gol yedi.", f.wins/f.n>=0.6?"positive":f.wins/f.n<=0.2?"warning":"neutral"));
    else out.push(row(t.name+" · Güncel form","En az 5 doğrulanmış maç gerekli.","warning"));
    const lg=metric(long,"Atılan gol"), la=metric(long,"Yenilen gol");
    if(g && a && lg && la && lg.sample_size>g.sample_size && la.sample_size>a.sample_size){
      const delta=g.average!-lg.average!, defence=a.average!-la.average!;
      const describe=(d:number)=>Math.abs(d)<0.15?"benzer düzeyde":fmt(Math.abs(d))+" "+(d>0?"artmış":"azalmış");
      out.push(row(t.name+" · Form trendi","Son "+g.sample_size+" maçın gol ortalaması son "+lg.sample_size+" maça göre "+describe(delta)+"; yenilen gol ortalaması "+describe(defence)+". Pencereler örtüşür; bu bir eğilim karşılaştırmasıdır."));
    }
    const vf=form(venue), vg=metric(venue,"Atılan gol"), va=metric(venue,"Yenilen gol");
    if(vf && vg && va) out.push(row(t.name+" · "+(i===0?"İç saha":"Deplasman"), "Son "+vf.n+" ilgili saha maçında "+vf.wins+" galibiyet; gol ortalamaları "+fmt(vg.average!)+" / "+fmt(va.average!)+" (atılan / yenilen)."));
    else out.push(row(t.name+" · Saha profili","Bu saha için yeterli doğrulanmış örnek yok.","warning"));
  }
  const elo=input.analysis?.elo;
  if(elo?.length===2 && elo.every(x=>valid(x)&&x>0)){
    const diff=elo[0]-elo[1];
    out.push(row("Kayıtlı rakip gücü · Elo",home.name+" "+fmt(elo[0])+" / "+away.name+" "+fmt(elo[1])+". "+(Math.abs(diff)<1?"Puanlar eşit.":(diff>0?home.name:away.name)+" "+fmt(Math.abs(diff))+" puan önde.")+" Dondurulmuş model puanlarıdır; kesin maç sonucu değildir."));
  }
  for(const key of ["Korner","İlk yarı korner","Sarı kart","Kırmızı kart"]){
    const h=metric(home.samples["home-10"],key), a=metric(away.samples["away-10"],key);
    if(h&&a)out.push(row(key+" · Saha karşılaştırması",home.name+" "+fmt(h.average!)+" ("+h.sample_size+" maç), "+away.name+" "+fmt(a.average!)+" ("+a.sample_size+" maç). Takımların kendi ortalamalarıdır; maç toplamı tahmini değildir."));
    else if ([10,20].some(n => metric(home.samples["all-"+n],key) && metric(away.samples["all-"+n],key))) {
      const n=metric(home.samples["all-10"],key) && metric(away.samples["all-10"],key) ? 10 : 20;
      const general=(t:Team)=>{
        const m=metric(t.samples["all-"+n],key)!;
        return t.name+" "+fmt(m.average!)+" ("+m.sample_size+" maç)";
      };
      out.push(row(key+" · Genel ortalama", "İç saha ve deplasman birlikte, son "+n+" maçta ölçülen değerler. "+general(home)+", "+general(away)+"."));
    }
    else if(loading)out.push(row(key+" · Güncelleniyor","Doğrulanmış maç istatistikleri bekleniyor."));
    else if(h||a){const m=h||a;out.push(row(key+" · Sınırlı veri",(h?home.name:away.name)+" "+fmt(m!.average!)+" ("+m!.sample_size+" maç); diğer takımda yeterli örnek yok.","warning"));}
    else out.push(row(key+" · Yetersiz veri","İki takım için de en az 5 teknik gözlem gerekli.","warning"));
  }
  return out;
}
