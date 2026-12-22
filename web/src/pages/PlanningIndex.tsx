import { Link } from "react-router-dom";
import { ProfileSummary } from "../api";
import { Icon, Status, usePoll } from "../components/ui";
import { count } from "../format";
import { DAY_LABELS, expandDays, kind, rateLabel, segments } from "./Planning";
import { t } from "../i18n";

/** Vue d'ensemble : la semaine type de chaque profil, avec accès direct à son planning. */
export default function PlanningIndex() {
  const { data } = usePoll<ProfileSummary[]>("/api/profiles", 10000);
  const list = (data || []).filter((p) => !p.invalid);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{t("Planning")}</h1>
          <p>{t("Chaque profil a sa semaine type : pauses et limites de débit par plage horaire, hors plage le débit du profil s'applique. Modifiable pendant la copie.")}</p>
        </div>
      </header>

      {data && !list.length && (
        <section className="card">
          <p style={{ margin: 0 }}>{t("Aucun profil pour l'instant : le planning se règle par profil de copie.")}</p>
          <div className="btn-row" style={{ marginTop: 12 }}><Link className="btn primary" to="/profiles/new"><Icon name="plus" />{t("Créer un profil")}</Link></div>
        </section>
      )}

      {list.map((p) => {
        const windows = p.schedule?.windows || [];
        const segs = segments(windows);
        return (
          <section className="card" key={p.name} aria-labelledby={`pl-${p.name}`}>
            <div className="card-head">
              <h2 id={`pl-${p.name}`} style={{ display: "flex", gap: 10, alignItems: "center" }}>
                {p.name} {p.job && <Status status={p.job.status} />}
              </h2>
              <Link className="btn" to={`/profiles/${p.name}/planning`}><Icon name="cal" />{t("Modifier le planning")}</Link>
            </div>
            <div className="table-wrap">
              <div className="mini-week" role="img" aria-label={t("Semaine type de {name} : {windows}", { name: p.name, windows: count(windows.length, t("plage"), t("plages")) })}>
                {DAY_LABELS.map((label, d) => (
                  <div className="mini-row" key={label}>
                    <span className="mini-day">{label}</span>
                    <div className="mini-lane">
                      {segs.filter((s) => s.day === d).map((s, k) => {
                        const w = windows[s.win];
                        return (
                          <i key={k} className={`b-${kind(w.rate)}`} title={t("{rateLabel} de {from} à {to}", { rateLabel: rateLabel(w.rate), from: w.from, to: w.to })}
                            style={{ left: `${(s.start / 1440) * 100}%`, width: `${((s.end - s.start) / 1440) * 100}%` }} />
                        );
                      })}
                    </div>
                  </div>
                ))}
                <div className="mini-row mini-scale" aria-hidden="true">
                  <span className="mini-day" />
                  <div className="mini-lane-scale">{[0, 6, 12, 18, 24].map((h) => <span key={h} style={{ left: `${(h / 24) * 100}%` }}>{h}h</span>)}</div>
                </div>
              </div>
            </div>
            <p className="muted" style={{ margin: "8px 0 0", fontSize: 13 }}>
              {windows.length
                ? windows.map((w) => `${expandDays(w.days).map((d) => DAY_LABELS[d]).join(", ")} ${w.from}–${w.to} : ${rateLabel(w.rate)}`).join(" · ")
                : t("Aucune plage : la copie tourne en continu.")}
              {" "}{t("Hors plage : {rate}", { rate: p.rate || t("illimité") })}.
            </p>
          </section>
        );
      })}
    </>
  );
}
