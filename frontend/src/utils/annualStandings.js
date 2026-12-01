import { ANNUAL_CLUBS } from '../config/annualTournament.js'
import { hasCompleteScore, isMatchPlayed } from './matchState.js'

export function formByClub(rows) {
  return new Map(rows.map(({ club_id, ultimos_5 }) => {
    let form = ultimos_5
    if (typeof form === 'string') {
      try { form = JSON.parse(form) } catch { form = [] }
    }
    return [club_id, Array.isArray(form) ? form.filter((value) => ['G', 'E', 'P'].includes(value)).slice(-5) : []]
  }))
}

export function compareAnnualMatchDates(a, b) {
  return (a.dia || '9999').localeCompare(b.dia || '9999') || a.fecha_id - b.fecha_id
}

export function annualStandings(matches, initialForm = []) {
  const forms = formByClub(initialForm)
  const rows = new Map(Object.entries(ANNUAL_CLUBS).map(([id, nombre]) => [
    Number(id), { clubes: { nombre }, pts: 0, pj: 0, pg: 0, pe: 0, pp: 0, gf: 0, gc: 0, dif: 0, ultimos_5: [...(forms.get(Number(id)) ?? [])] },
  ]))

  for (const match of [...matches].sort(compareAnnualMatchDates)) {
    if (!isMatchPlayed(match) || !hasCompleteScore(match)) continue
    const local = rows.get(match.local_id)
    const visitor = rows.get(match.visitante_id)
    if (!local || !visitor || local === visitor) continue
    const localGoals = Number(match.goles_local)
    const visitorGoals = Number(match.goles_visitante)
    for (const [row, gf, gc] of [[local, localGoals, visitorGoals], [visitor, visitorGoals, localGoals]]) {
      row.pj += 1
      row.gf += gf
      row.gc += gc
      row.dif += gf - gc
      if (gf > gc) {
        row.pg += 1
        row.pts += 3
        row.ultimos_5.push('G')
      } else if (gf === gc) {
        row.pe += 1
        row.pts += 1
        row.ultimos_5.push('E')
      } else {
        row.pp += 1
        row.ultimos_5.push('P')
      }
    }
  }
  return [...rows.values()]
    .map((row) => ({ ...row, ultimos_5: row.ultimos_5.slice(-5) }))
    .sort((a, b) => b.pts - a.pts || b.dif - a.dif || b.gf - a.gf)
}
