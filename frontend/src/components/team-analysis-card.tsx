import { Info } from "lucide-react";
import styles from "./r2-learning.module.css";

export const formWindows = [5, 10, 20] as const;
export type FormSample = {
  matches: number; first_date?: string | null; last_date?: string | null; status?: string;
  form?: string[]; wins?: number; draws?: number; losses?: number; points_per_match?: number;
  goals_for?: number; goals_against?: number;
};
type Metric = { average: number; matches: number; total?: number };
type TechnicalMetrics = Partial<Record<"corners_for" | "corners_against" | "yellow_cards" | "red_cards" | "first_half_corners_for" | "first_half_corners_against", Metric | null>>;
export type Technical = { status: string; metrics?: TechnicalMetrics;
  windows?: Partial<Record<5 | 10 | 20, { fixtures: number; metrics: TechnicalMetrics; home: TechnicalMetrics; away: TechnicalMetrics }>>;
};
export type TeamProfile = {
  team: string; windows?: Partial<Record<number, FormSample>>; home: FormSample; away: FormSample;
  venue_windows?: Partial<Record<number, { home: FormSample; away: FormSample }>>;
  technical?: Technical;
};

const labels: Record<string, string> = { W: "G", D: "B", L: "M" };
const number = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });
export const metricValue = (value: number | null | undefined) =>
  typeof value === "number" && Number.isFinite(value) ? number.format(value) : "—";

export function AnalysisNotice() {
  return <aside className={styles.notice} aria-label="Analiz veri kapsamı">
    <Info aria-hidden="true" size={17} />
    <p>Bu analiz yalnız doğrulanmış mevcut örneklem üzerinden hesaplanır.
      Yetersiz veri bulunan pencerelerde sonuçlar gösterilmez.
      Korner ve kart istatistikleri yalnız mevcutsa gösterilir.</p>
  </aside>;
}

export const hasCompleteWindow = (sample: FormSample | undefined, size: number) =>
  sample?.matches === size && (!sample.status || sample.status === "AVAILABLE");

export function WindowCard({ size, sample }: { size: number; sample?: FormSample }) {
  const complete = hasCompleteWindow(sample, size);
  return <section className={styles.window} data-form-window={size} data-complete={Boolean(complete)}>
    <h4>Son {size} maç</h4>
    {sample ? <>
      <p className={styles.muted}>Kullanılan örnek: {sample.matches}</p>
      <p className={styles.muted}>{sample.first_date && sample.last_date
        ? <><time dateTime={sample.first_date}>{sample.first_date}</time>{" – "}<time dateTime={sample.last_date}>{sample.last_date}</time></>
        : "Tarih aralığı yok"}</p>
      {complete ? <>
        <p aria-label="Yeniden eskiye maç sonuçları" className={styles.formResults}>
          {sample.form?.map((value, index) => <span key={index} data-result={value}>{labels[value] ?? "—"}</span>)}
        </p>
        <dl className={styles.metrics}>
          <div><dt>Puan / maç</dt><dd>{metricValue(sample.points_per_match)}</dd></div>
          <div><dt>Atılan / yenen gol ort.</dt><dd>{metricValue(sample.goals_for)} / {metricValue(sample.goals_against)}</dd></div>
        </dl>
      </> : <>
        <strong className={styles.insufficient}>Yetersiz veri</strong>
        <p>Son {size} maç için {sample.matches ? `yalnızca ${sample.matches} doğrulanmış maç bulundu.` : "doğrulanmış örnek bulunamadı."}</p>
      </>}
    </> : <p className={styles.insufficient}>Bu pencere için örneklem bilgisi alınamadı.</p>}
  </section>;
}

export function TechnicalBlocks({ technical }: { technical?: Technical }) {
  const metrics = technical?.status === "AVAILABLE" ? technical.metrics : undefined;
  const groups = [
    { title: "Korner", empty: "Henüz korner verisi yok", items: [
      ["Ortalama korner", metrics?.corners_for],
      ["Ortalama yenilen korner", metrics?.corners_against],
    ] as const },
    { title: "Kart", empty: "Henüz kart verisi yok", items: [
      ["Sarı kart ortalaması", metrics?.yellow_cards],
      ["Kırmızı kart ortalaması", metrics?.red_cards],
    ] as const },
  ];
  return <>{groups.map(group => {
    const available = group.items.some(([, metric]) => metric && metric.matches > 0 && Number.isFinite(metric.average));
    return <section className={styles.teamSection} key={group.title}>
      <h4>{group.title}</h4>
      {available ? <dl className={styles.metrics}>{group.items.map(([label, metric]) =>
        <div key={label}><dt>{label}</dt><dd>{metric && metric.matches > 0 && Number.isFinite(metric.average)
          ? <>{metricValue(metric.average)} <small>· {metric.matches} maç</small></> : "Veri yok"}</dd></div>
      )}</dl> : <p className={styles.muted}>{technical?.status === "NOT_VERIFIED"
        ? "Doğrulanmış istatistik kaynağına ulaşılamadı." : group.empty}</p>}
    </section>;
  })}</>;
}

export function TeamAnalysisCard({ team }: { team: TeamProfile }) {
  const size = [...formWindows].reverse().find(value => hasCompleteWindow(team.windows?.[value], value));
  const complete = size === undefined ? undefined : team.windows?.[size];
  return <article className={styles.card} data-team-analysis>
    <h3>{team.team}</h3>
    <section className={styles.teamSection}><h4>Form özeti</h4>
      <div className={styles.windows}>
        {formWindows.map(size => <WindowCard key={size} size={size} sample={team.windows?.[size]} />)}
      </div>
    </section>
    <section className={styles.teamSection}><h4>Gol dengesi ve saha performansı</h4>
      {complete ? <p>Son {complete.matches} maçta gol ortalaması <strong>{metricValue(complete.goals_for)} atılan · {metricValue(complete.goals_against)} yenen</strong></p>
        : <p className={styles.muted}>Gol ortalaması için yeterli doğrulanmış maç yok.</p>}
      <dl className={styles.metrics}>
        {([["İç saha", team.home], ["Deplasman", team.away]] as const).map(([label, sample]) =>
          <div key={label}><dt>{label}</dt><dd>{sample.matches
            ? <>{sample.matches} maç · {metricValue(sample.points_per_match)} puan / maç</> : "Örneklem yok"}</dd></div>)}
      </dl>
    </section>
    <TechnicalBlocks technical={team.technical} />
  </article>;
}
