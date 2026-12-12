import { useState } from "react";
import { Activity, BarChart3, Flag, Layers3, MessageSquareText, Shield } from "lucide-react";
import { formWindows, hasCompleteWindow, metricValue, type FormSample, type TeamProfile } from "./team-analysis-card";
import css from "./advanced-match-analysis.module.css";

type Window = (typeof formWindows)[number];
type Pair<T> = readonly [T, T];
type Commentary = { model: string; sections: Record<string, { evidence_id: string; text: string }[]> };
const outcomes: Record<string, [string, string]> = {
  W: ["G", "Galibiyet"], D: ["B", "Beraberlik"], L: ["M", "Mağlubiyet"],
};
const positions = ["Ev sahibi", "Deplasman"] as const;
const hasNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value) && value >= 0;

function verifiedWindow(team: TeamProfile, size: Window) {
  const sample = team.windows?.[size];
  return hasCompleteWindow(sample, size) ? sample : undefined;
}

function TeamMark({ team, away }: { team: string; away?: boolean }) {
  const initials = team.trim().split(/[\s-]+/u).slice(0, 2)
    .map(word => Array.from(word)[0]).join("").toLocaleUpperCase("tr-TR");
  return <span className={css.teamMark} data-away={Boolean(away)} aria-hidden="true">{initials}</span>;
}

export function MatchBanner({ teams, context, kickoff }: {
  teams?: Pair<string>; context: string; kickoff?: string;
}) {
  return <header className={css.banner}>
    <div className={css.bannerTop}>
      <h1 id="analysis-v2-heading"><Activity size={18} aria-hidden="true" /> Gelişmiş maç analizi</h1>
      <p>{context}</p>
    </div>
    {teams && <div className={css.matchup} role="group" aria-label={teams.join(" – ")}>
      {teams.map((team, index) => <div className={css.matchTeam} key={team}>
        <TeamMark team={team} away={index === 1} />
        <div><p>{positions[index]}</p><strong>{team}</strong></div>
      </div>)}
      <span className={css.matchDivider} aria-hidden="true">VS</span>
    </div>}
    <p className={css.bannerMeta}>{kickoff ?? "Doğrulanmış maç istatistikleri"}</p>
  </header>;
}

function FormLine({ team, size, index, sourceReported }: { team: TeamProfile; size: Window; index: number; sourceReported?: boolean }) {
  const sample = verifiedWindow(team, size);
  const count = team.windows?.[size]?.matches;
  const form = sample?.form?.flatMap(value => outcomes[value] ? [{ value, label: outcomes[value] }] : []);
  return <section className={css.formTeam} data-form-window={size} data-complete={Boolean(sample)}>
    <header><span className={css.sideDot} data-away={index === 1} /><h3>{team.team}</h3></header>
    {form?.length ? <ol className={css.form} aria-label="Yeniden eskiye maç sonuçları">
      {form.map(({ value, label }, i) => <li key={i} data-result={value} aria-label={label[1]} title={label[1]}>{label[0]}</li>)}
    </ol> : <p className={css.empty}>
      {count === undefined ? "Örneklem bilgisi yok." : count < size
        ? `${count} / ${size} ${sourceReported ? "kaynak bildirimli" : "doğrulanmış"} maç. Bu pencere için veri yetersiz.` : "Maç sonuçları bulunamadı."}
    </p>}
  </section>;
}

function GoalChart({ teams, samples }: { teams: Pair<TeamProfile>; samples: Pair<FormSample | undefined> }) {
  const values = samples.map(sample => [sample?.goals_for, sample?.goals_against]);
  const plotted = values.flat().filter(hasNumber);
  const maximum = Math.max(1, Math.ceil(Math.max(...plotted, 0)));
  return <article className={css.dashboardCard}>
    <h2><BarChart3 size={21} aria-hidden="true" /> Gol istatistikleri</h2>
    <p className={css.subtitle}>Seçili form penceresinde maç başına ortalama</p>
    {plotted.length > 0 && <div className={css.legend}>
      <span data-tone="scored">Atılan</span><span data-tone="allowed">Yenilen</span>
      <small>Ölçek 0–{maximum} gol</small>
    </div>}
    <div className={css.goalGroups}>
      {teams.map((team, index) => <section key={team.team} className={css.goalGroup}>
        {values[index].some(hasNumber) ? <dl className={css.columns}>
          {(["Atılan", "Yenilen"] as const).map((name, column) => {
            const value = values[index][column];
            return <div key={name} className={css.column} data-tone={column === 0 ? "scored" : "allowed"}>
              <dt>{name}</dt>
              <dd>{hasNumber(value) && <span className={css.columnFill} style={{ height: `${value / maximum * 100}%` }} aria-hidden="true" />}
                <span className={css.columnNumber}>{hasNumber(value) ? metricValue(value) : "Veri yok"}</span></dd>
            </div>;
          })}
        </dl> : <p className={css.empty}>Bu pencere için gol verisi yok.</p>}
        <h3>{team.team}</h3>
      </section>)}
    </div>
  </article>;
}

function StatBar({ label, value, maximum, unit, away }: {
  label: string; value?: number; maximum: number; unit: string; away?: boolean;
}) {
  return <div className={css.statBar} data-away={Boolean(away)}>
    <div><span>{label}</span><strong>{hasNumber(value) ? `${metricValue(value)} ${unit}` : "Veri yok"}</strong></div>
    {hasNumber(value) && <meter aria-label={label} min={0} max={maximum} value={value} />}
  </div>;
}

function VenueChart({ teams, size }: { teams: Pair<TeamProfile>; size: Window }) {
  return <article className={css.dashboardCard}>
    <h2><Flag size={21} aria-hidden="true" /> Ev / Deplasman</h2>
    <p className={css.subtitle}>Maç başına puan · 0–3</p>
    {teams.map((team, index) => <section key={team.team} className={css.venueTeam}>
      <h3>{team.team}</h3>
      {(["home", "away"] as const).map((venue, side) => {
        const sample = team.venue_windows?.[size]?.[venue] ?? team[venue];
        const label = side === 0 ? "İç saha" : "Deplasman";
        return <StatBar key={venue} label={sample.matches ? `${label} · ${sample.matches} maç` : label}
          value={sample.matches ? sample.points_per_match : undefined} maximum={3} unit="puan" away={index === 1} />;
      })}
    </section>)}
  </article>;
}

export function EvaluationCard({ teams, scores, label }: {
  teams: Pair<TeamProfile>; scores?: Pair<number>; label?: string;
}) {
  return <article className={css.dashboardCard}>
    <h2><Layers3 size={21} aria-hidden="true" /> Takım değerlendirmesi</h2>
    {scores ? <>
      <p className={css.subtitle}>İstatistiksel değerlendirme puanı · 0–100</p>
      {teams.map((team, index) => <StatBar key={team.team} label={team.team} value={scores[index]}
        maximum={100} unit="puan" away={index === 1} />)}
      {label && <p className={css.assessmentLabel}>{label}</p>}
    </> : <p className={css.empty}>Değerlendirme için yeterli doğrulanmış veri yok.</p>}
  </article>;
}

function CommentaryCard({ commentary, sourceReported }: { commentary?: Commentary | null; sourceReported?: boolean }) {
  const claims = commentary && [...new Map(Object.values(commentary.sections).flat()
    .map(claim => [claim.evidence_id, claim.text]))];
  return <article className={`${css.dashboardCard} ${css.commentary}`} aria-label={sourceReported ? "Maç Analisti Yorumu" : "İstatistiksel AI yorumu"}>
    <h2><MessageSquareText size={21} aria-hidden="true" /> {sourceReported ? "Maç Analisti Yorumu" : "İstatistiksel AI yorumu"}</h2>
    {claims?.length ? <ul>{claims.map(([id, statement]) => <li key={id}>{statement}</li>)}</ul>
      : <p className={css.empty}>{sourceReported ? "Bu örneklem için istatistiksel yorum bulunamadı." : "Bu maç için arşivlenmiş AI yorumu bulunamadı."}</p>}
  </article>;
}

const technicalCards = [
  { label: "Korner", style: "corner", fields: [["corners_for", "Kazanılan"], ["corners_against", "Rakip"]] },
  { label: "İlk yarı korner", style: "corner", fields: [["first_half_corners_for", "Kazanılan"], ["first_half_corners_against", "Rakip"]] },
  { label: "Sarı kart", style: "yellow", fields: [["yellow_cards", "Sarı kart"]] },
  { label: "Kırmızı kart", style: "red", fields: [["red_cards", "Kırmızı kart"]] },
] as const;

function TechnicalCards({ teams, size, sourceReported }: { teams: Pair<TeamProfile>; size: Window; sourceReported?: boolean }) {
  const [venue, setVenue] = useState<"metrics" | "home" | "away">("metrics");
  return <section className={css.technical} aria-label="Korner ve kart kapsamı">
    <header className={css.technicalHeader}>
      <div><h2>Teknik istatistikler</h2><p className={css.subtitle}>Son {size} tamamlanmış maç</p></div>
      <div className={css.windowPicker} role="group" aria-label="Teknik saha kapsamı">
        {([["metrics", "Tümü"], ["home", "İç saha"], ["away", "Deplasman"]] as const).map(([key, label]) =>
          <button key={key} type="button" aria-pressed={venue === key} onClick={() => setVenue(key)}>{label}</button>)}
      </div>
    </header>
    {technicalCards.filter(card => sourceReported || card.label !== "İlk yarı korner").map(card => <article key={card.label} className={css.dashboardCard}>
      <h2><Shield size={20} data-stat={card.style} aria-hidden="true" /> {card.label}</h2>
      <ul>{teams.map((team, index) => {
        const metrics = team.technical?.windows?.[size]?.[venue];
        return <li key={team.team}><strong>{team.team}</strong>
          {card.fields.map(([key, label]) => {
            const metric = metrics?.[key];
            const values = teams.map(item => item.technical?.windows?.[size]?.[venue]?.[key]?.average).filter(hasNumber);
            const maximum = Math.max(1, Math.ceil(Math.max(...values, 0)));
            return metric && metric.matches > 0 && hasNumber(metric.average)
              ? <div key={key}>
                <StatBar label={card.fields.length > 1 ? label : "Ortalama"} value={metric.average}
                  maximum={maximum} unit="/ maç" away={index === 1} />
                <span>{metric.matches} maç{hasNumber(metric.total) && <> · Toplam <b>{metricValue(metric.total)}</b></>}</span>
              </div>
              : <p className={css.empty} key={key}>{card.fields.length > 1 ? `${label} · ` : ""}{sourceReported ? "Kaynak verisi yok." : "Doğrulanmış veri yok."}</p>;
          })}
        </li>;
      })}</ul>
    </article>)}
  </section>;
}

export function MatchDashboard({ teams, scores, advantage, commentary, selectedSize, onSizeChange, sourceReported }: {
  teams: Pair<TeamProfile>; scores?: Pair<number>; advantage?: string;
  commentary?: Commentary | null;
  selectedSize?: Window;
  onSizeChange?: (size: Window) => void;
  sourceReported?: boolean;
}) {
  const [localSize, setSize] = useState<Window>(5);
  const size = selectedSize ?? localSize;
  return <div className={css.dashboard}>
    <article className={`${css.dashboardCard} ${css.fullWidth}`}>
      <header className={css.cardHeader}>
        <h2><Activity size={21} aria-hidden="true" /> Takım formu</h2>
        <div className={css.windowPicker} role="group" aria-label="Form penceresi">
          {formWindows.map(window => <button key={window} type="button" aria-pressed={window === size}
            onClick={() => { setSize(window); onSizeChange?.(window); }}>Son {window} maç</button>)}
        </div>
      </header>
      <div className={css.formTeams} aria-live="polite">
        {teams.map((team, index) => <FormLine key={team.team} team={team} index={index} size={size} sourceReported={sourceReported} />)}
      </div>
      <div className={css.legend}>{Object.entries(outcomes).map(([key, [, label]]) =>
        <span key={key} data-tone={key}>{label}</span>)}</div>
    </article>
    <GoalChart teams={teams} samples={[verifiedWindow(teams[0], size), verifiedWindow(teams[1], size)]} />
    <VenueChart teams={teams} size={size} />
    <EvaluationCard teams={teams} scores={scores} label={advantage} />
    <CommentaryCard commentary={commentary} sourceReported={sourceReported} />
    <TechnicalCards teams={teams} size={size} sourceReported={sourceReported} />
  </div>;
}
