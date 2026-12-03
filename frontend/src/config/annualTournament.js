export const ANNUAL_TOURNAMENT_SLUG = 'campeon-del-ano-2026'
export const ANNUAL_TOURNAMENT_ID = 4
export const ANNUAL_TOURNAMENT_PATH = '/campeon-2026'
export const ANNUAL_LINEUPS_PENDING = 'Falta verificar la fuente oficial de alineaciones del triangular. Para cargar marcadores, elegí Resultados.'

export const ANNUAL_CLUBS = {
  6: 'Dep. Arenaza',
  7: 'Dep. Gral Pinto',
  10: 'San Martin',
}

// Initial fixture shared by Dep. Arenaza on December 1, 2026.
export const ANNUAL_FIXTURE = [
  [3, 10, 7],
  [6, 6, 10],
  [9, 7, 6],
  [13, 7, 10],
  [16, 10, 6],
  [20, 6, 7],
].map(([day, local_id, visitante_id], index) => ({
  fecha_id: index + 1,
  dia: `2026-12-${String(day).padStart(2, '0')}`,
  local_id,
  visitante_id,
}))
