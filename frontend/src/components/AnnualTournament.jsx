import { useEffect, useState } from 'react'
import { ANNUAL_CLUBS, ANNUAL_FIXTURE, ANNUAL_TOURNAMENT_SLUG } from '../config/annualTournament'
import { annualStandings } from '../utils/annualStandings'
import { getEscudoPath, supabase } from '../utils/supabase'
import { hasCompleteScore, isMatchPlayed } from '../utils/matchState'
import { isMatchLive } from '../utils/matchTiming'
import { buildLineupScorerLabels } from '../utils/lineupScorers'
import { useMatchClock } from '../hooks/useMatchClock'
import LiveMatchBadge from './LiveMatchBadge'
import MatchRoundBadge from './MatchRoundBadge'
import MatchScore from './MatchScore'
import StandingsTable from './StandingsTable'

const formatDay = new Intl.DateTimeFormat('es-AR', {
  day: '2-digit', month: '2-digit', timeZone: 'UTC',
})

function Club({ id, home = false }) {
  const name = ANNUAL_CLUBS[id]
  return (
    <span className={`flex min-w-0 flex-1 items-center gap-1 text-xs font-extrabold text-green-50 sm:text-sm ${home ? 'flex-row-reverse text-right' : ''}`}>
      <img src={getEscudoPath(name)} alt='' className='h-6 w-6 shrink-0 object-contain' />
      {name === 'San Martin' ? 'San Martín' : name}
    </span>
  )
}

export default function AnnualTournament() {
  const [tournament, setTournament] = useState(null)
  const [initialForm, setInitialForm] = useState([])
  const [scorers, setScorers] = useState({})
  const [error, setError] = useState('')
  const now = useMatchClock()

  useEffect(() => {
    let cancelled = false
    async function load() {
      const { data: edition, error: editionError } = await supabase.from('torneos')
        .select('id').eq('slug', ANNUAL_TOURNAMENT_SLUG).maybeSingle()
      if (cancelled) return
      if (editionError) {
        setError('No se pudo consultar el triangular.')
        return
      }
      if (!edition) {
        // The local preview can show the previous edition before the migration is applied.
        const { data: previous } = await supabase.from('torneos')
          .select('id').eq('slug', 'primavera-verano-2026').maybeSingle()
        if (cancelled || !previous) return
        const { data: form } = await supabase.from('posiciones')
          .select('club_id,ultimos_5').eq('torneo_id', previous.id).eq('categoria_id', 1)
          .in('club_id', Object.keys(ANNUAL_CLUBS).map(Number))
        if (!cancelled && form) setInitialForm(form)
        return
      }

      const [fixturesResult, formResult] = await Promise.all([
        supabase.from('partidos')
          .select('id,fecha_id,dia,hora,local_id,visitante_id,estado,goles_local,goles_visitante')
          .eq('torneo_id', edition.id).eq('categoria_id', 1).not('visitante_id', 'is', null)
          .order('fecha_id'),
        supabase.from('racha_inicial_torneo').select('club_id,ultimos_5')
          .eq('torneo_id', edition.id).eq('categoria_id', 1),
      ])
      if (cancelled) return
      if (!fixturesResult.error) setTournament({ id: edition.id, matches: fixturesResult.data })
      if (!formResult.error) setInitialForm(formResult.data ?? [])
      if (fixturesResult.error || formResult.error) setError('No se pudieron cargar todos los datos del triangular.')
      const played = (fixturesResult.data ?? []).filter(isMatchPlayed)
      if (played.length) {
        const { data } = await supabase.from('alineaciones')
          .select('partido_id,equipo_id,nombre,goleo,goles_en_contra')
          .in('partido_id', played.map(({ id }) => id)).or('goleo.gt.0,goles_en_contra.gt.0')
        if (!cancelled) setScorers(buildLineupScorerLabels(played, data))
      }
    }
    void load()
    return () => { cancelled = true }
  }, [])

  const fixtures = tournament?.matches ?? ANNUAL_FIXTURE

  return (
    <div className='space-y-5'>
      {error && <p role='status' className='text-sm text-yellow-200'>{error}</p>}
      <section aria-labelledby='triangular-fixture'>
        <h2 id='triangular-fixture' className='mb-3 text-lg font-black uppercase tracking-wide text-green-50'>Fixture del triangular</h2>
        <div className='grid gap-4 lg:grid-cols-2'>
          {['Ida', 'Vuelta'].map((leg, index) => (
            <div key={leg} className='overflow-hidden rounded-2xl border border-green-800/60 bg-[#0b2e1a]'>
              <h3 className='border-b border-green-800/60 bg-[#092716] px-4 py-3 text-sm font-black uppercase tracking-widest text-yellow-200'>{leg}</h3>
              <ol className='divide-y divide-green-800/50 bg-green-950/20'>
                {fixtures.filter((match) => (match.fecha_id > 3) === Boolean(index)).map((match) => {
                  const played = isMatchPlayed(match) && hasCompleteScore(match)
                  const freeId = Object.keys(ANNUAL_CLUBS).map(Number).find((id) => id !== match.local_id && id !== match.visitante_id)
                  const freeName = ANNUAL_CLUBS[freeId]
                  const day = match.dia ? formatDay.format(new Date(`${match.dia}T12:00:00Z`)) : ''
                  const state = String(match.estado || '').trim().toLowerCase()
                  const hasNote = state && !['programado', 'jugado'].includes(state)
                  return (
                    <li key={match.fecha_id} className='flex flex-col px-3 py-2.5 text-xs transition-colors hover:bg-green-400/[0.055]'>
                      <div className='mb-1.5 flex items-center justify-between gap-2'>
                        <div className='font-[var(--font-display)] text-[10px] font-bold uppercase tracking-[0.1em] text-green-600 sm:text-xs'>
                          {played ? (
                            <span>{day} <span className='font-semibold text-green-400'>Jugado</span></span>
                          ) : hasNote ? (
                            <span className={state === 'suspendido' ? 'text-red-400' : 'text-yellow-400'}>{match.estado}</span>
                          ) : isMatchLive(match, now) ? (
                            <LiveMatchBadge />
                          ) : (
                            <span>{day && `${day} - `}{match.hora ? `${match.hora.slice(0, 5)}hs` : 'A definir'}</span>
                          )}
                        </div>
                        <MatchRoundBadge fechaId={match.fecha_id} />
                      </div>
                      <div className='flex items-center gap-2'>
                        <Club id={match.local_id} home />
                        <span className='flex min-w-[46px] shrink-0 items-center justify-center rounded-md bg-black/15 px-1.5 py-1'>
                          {played ? <MatchScore match={match} /> : <span className='font-[var(--font-display)] text-xs font-bold uppercase text-green-600'>vs</span>}
                        </span>
                        <Club id={match.visitante_id} />
                      </div>
                      {played && (scorers[match.id]?.local.length > 0 || scorers[match.id]?.visitor.length > 0) && (
                        <div className='mt-1 grid grid-cols-2 gap-4 text-xs text-green-200'>
                          <span className='text-right'>{scorers[match.id].local.join(' · ')}</span>
                          <span>{scorers[match.id].visitor.join(' · ')}</span>
                        </div>
                      )}
                      {freeName && (
                        <p className='mt-2 flex items-center justify-center gap-2 border-t border-green-800/35 pt-2 text-xs sm:text-sm'>
                          <span className='font-medium text-green-100'>{freeName.replace('Dep. ', 'Deportivo ').replace('San Martin', 'San Martín')}</span>
                          <img src={getEscudoPath(freeName)} alt='' className='h-4 w-4 shrink-0 object-contain sm:h-5 sm:w-5' />
                          <span className='font-semibold uppercase text-green-500'>Libre</span>
                        </p>
                      )}
                    </li>
                  )
                })}
              </ol>
            </div>
          ))}
        </div>
      </section>

      <section aria-labelledby='triangular-table' className='overflow-hidden rounded-2xl border border-green-800/60 bg-[#0b2e1a]'>
        <h2 id='triangular-table' className='border-b border-green-800/60 bg-[#092716] px-4 py-3.5 text-xl font-black uppercase tracking-wide text-green-50'>Tabla de posiciones</h2>
        <div className='p-3 sm:p-4'><StandingsTable rows={annualStandings(fixtures, initialForm)} torneoId={tournament?.id} /></div>
      </section>
    </div>
  )
}
