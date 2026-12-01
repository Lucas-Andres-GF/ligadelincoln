import { useState, useEffect, useMemo } from "react";
import { createClient } from "@supabase/supabase-js";
import { slugify } from "../utils/slugify";
import { ACTIVE_TORNEO_ID } from "../config/torneo";
import { ANNUAL_TOURNAMENT_SLUG } from "../config/annualTournament";
import { compareAnnualMatchDates, formByClub } from "../utils/annualStandings";
import { withTorneoParam } from "../utils/torneoSelection";
import { buildMatchStateUpdate, hasCompleteScore, isMatchPlayed } from "../utils/matchState";

const CATEGORIAS = [
  { id: 1, nombre: "primera" },
  { id: 2, nombre: "septima" },
  { id: 3, nombre: "octava" },
  { id: 4, nombre: "novena" },
  { id: 5, nombre: "decima" },
];

function getEscudoPath(nombre) {
  if (!nombre) return '/escudos/argentino.png'
  const mapa = {
    'argentino': '/escudos/argentino.png',
    'atl. pasteur': '/escudos/atl.pasteur.png',
    'atl. roberts': '/escudos/atl.roberts.png',
    'ca. pintense': '/escudos/ca.pintense.png',
    'c a pintense': '/escudos/ca.pintense.png',
    'ca pintense': '/escudos/ca.pintense.png',
    'pintense': '/escudos/ca.pintense.png',
    'caset': '/escudos/caset.png',
    'dep. arenaza': '/escudos/dep.arenaza.png',
    'dep. gral pinto': '/escudos/dep.pinto.png',
    'dep gral pinto': '/escudos/dep.pinto.png',
    'el linqueño': '/escudos/el.linqueño.png',
    'juventad-unida': '/escudos/juventud.unida.png',
    'juventadunida': '/escudos/juventud.unida.png',
    'juventud-unida': '/escudos/juventud.unida.png',
    'juventudunida': '/escudos/juventud.unida.png',
    'san martin': '/escudos/san.martin.png',
    'villa francia': '/escudos/villa.francia.png',
    'cael': '/escudos/el.linqueño.png',
  }
  const keyConEspacios = nombre.toLowerCase().trim()
  const keySinEspacios = nombre.toLowerCase().replace(' ', '').trim()
  return mapa[keyConEspacios] || mapa[keySinEspacios] || '/escudos/argentino.png'
}

function parseDate(dia) {
  if (!dia) return null;
  const anio = new Date().getFullYear();
  if (dia.includes("/")) {
    const parts = dia.split("/");
    if (parts.length === 3) {
      const [dd, mm, aa] = parts;
      return new Date(aa.includes("20") ? anio : `20${aa}`, parseInt(mm) - 1, parseInt(dd));
    }
    const [dd, mm] = parts.map(Number);
    if (dd > 12) {
      return new Date(anio, parseInt(mm) - 1, dd);
    }
    return new Date(anio, dd - 1, parseInt(mm));
  }
  if (dia.includes("-")) {
    const [aa, mm, dd] = dia.split("-");
    return new Date(aa.includes("20") ? anio : `20${aa}`, parseInt(mm) - 1, parseInt(dd));
  }
  return null;
}

function formatearFecha(dia) {
  if (!dia) return "";
  if (dia.includes("/")) return dia;
  if (dia.includes("-")) {
    const [aa, mm, dd] = dia.split("-");
    return `${dd}/${mm}`;
  }
  return dia;
}

function detectarFechaActual(grouped) {
  const hoy = new Date();
  hoy.setHours(0, 0, 0, 0);
  const anio = hoy.getFullYear();

  let mejor = null;
  let menorDiff = Infinity;
  let fechas = Object.keys(grouped)
    .map(Number)
    .sort((a, b) => a - b);

  for (const fechaNum of fechas) {
    const dia = grouped[fechaNum][0]?.dia;
    if (!dia) continue;
    let fechaPartido;
    if (dia.includes("/")) {
      const [dd, mm] = dia.split("/").map(Number);
      fechaPartido = new Date(anio, mm - 1, dd);
    } else {
      fechaPartido = new Date(dia);
    }
    const diff = fechaPartido - hoy;
    if (diff >= 0 && diff < menorDiff) {
      menorDiff = diff;
      mejor = Number(fechaNum);
    }
  }

  if (mejor === null) {
    mejor = fechas.length > 0 ? Math.min(...fechas) : null;
  }

  return mejor;
}

export default function AdminPartidos({ supabaseUrl, supabaseKey }) {
  const supabase = useMemo(() => createClient(supabaseUrl, supabaseKey), [supabaseUrl, supabaseKey]);
  const [annual, setAnnual] = useState(null);
  const [torneoId, setTorneoId] = useState(ACTIVE_TORNEO_ID);

  useEffect(() => {
    let cancelled = false;
    async function loadAnnualTournament() {
      const { data } = await supabase.from("torneos").select("id,nombre")
        .eq("slug", ANNUAL_TOURNAMENT_SLUG).maybeSingle();
      if (!cancelled && data) setAnnual(data);
    }
    void loadAnnualTournament();
    return () => { cancelled = true; };
  }, [supabase]);

  const isAnnual = annual !== null && torneoId === annual.id;
  return (
    <>
      {annual && (
        <label className="mx-4 mt-4 grid max-w-sm gap-1 text-sm font-semibold text-green-100">
          Torneo para editar partidos
          <select className="rounded-lg border border-green-800 bg-green-950 p-2" value={torneoId ?? ""} onChange={(e) => setTorneoId(Number(e.target.value) || null)}>
            <option value={ACTIVE_TORNEO_ID ?? ""}>Torneo principal</option>
            <option value={annual.id}>{annual.nombre}</option>
          </select>
        </label>
      )}
      <MatchEditor key={torneoId} supabase={supabase} torneoId={torneoId} isAnnual={isAnnual} />
    </>
  );
}

function MatchEditor({ supabase, torneoId, isAnnual }) {
  const totalFechas = isAnnual ? 6 : 11;
  const [categoria, setCategoria] = useState(1);
  const [allMatches, setAllMatches] = useState({});
  const [fechaActual, setFechaActual] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [editando, setEditando] = useState({});
  const [guardando, setGuardando] = useState(false);
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [partidoEditando, setPartidoEditando] = useState(null);

  useEffect(() => {
    if (torneoId === null) {
      setAllMatches({});
      setFechaActual(null);
      setError("Falta configurar un ID de torneo activo válido para administrar partidos.");
      setLoading(false);
      return;
    }
    fetchPartidos();
  }, [categoria]);

  async function fetchPartidos() {
    setAllMatches({});
    setFechaActual(null);
    if (torneoId === null) {
      setError("Falta configurar un ID de torneo activo válido para administrar partidos.");
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const { data, error } = await supabase
        .from("partidos")
        .select(`
          id,
          fecha_id,
          dia,
          hora,
          goles_local,
          goles_visitante,
          estado,
          arbitro,
          cancha,
          categoria_id,
          torneo_id,
          local_id,
          visitante_id,
          local:local_id ( nombre ),
          visitante:visitante_id ( nombre )
        `)
        .eq("categoria_id", categoria)
        .eq("torneo_id", torneoId)
        .order("fecha_id")
        .order("id");

      if (error) {
        console.error("Supabase error:", error);
        setError(error.message);
      } else {
        const grouped = {};
        for (const m of data) {
          if (!grouped[m.fecha_id]) grouped[m.fecha_id] = [];
          grouped[m.fecha_id].push(m);
        }
        
        // Ordenar cada fecha por dia y hora
        for (const fecha of Object.keys(grouped)) {
          grouped[fecha].sort((a, b) => {
            // LIBRE siempre al final
            if (a.visitante_id === null && b.visitante_id !== null) return 1;
            if (b.visitante_id === null && a.visitante_id !== null) return -1;
            
            const fechaA = parseDate(a.dia);
            const fechaB = parseDate(b.dia);
            if (fechaA && fechaB) {
              if (fechaA.getTime() !== fechaB.getTime()) {
                return fechaA - fechaB;
              }
            } else if (fechaA) return -1;
            else if (fechaB) return 1;
            
            const horaA = a.hora || "";
            const horaB = b.hora || "";
            return horaA.localeCompare(horaB);
          });
        }
        
        setAllMatches(grouped);
        setFechaActual(detectarFechaActual(grouped));
        setError(null);
      }
    } catch (e) {
      console.error("Catch error:", e);
      setError(e.message);
    }
    setLoading(false);
  }

  function getEditing(id) {
    return editando?.[id];
  }

  async function recalcularPosiciones(categoriaId) {
    if (torneoId === null) {
      throw new Error("No hay un torneo activo válido configurado.");
    }
    const [{ data: posiciones, error: posicionesError }, { data: partidos, error: partidosError }, initialForm] = await Promise.all([
      supabase
        .from("posiciones")
        .select("id, torneo_id, categoria_id, club_id")
        .eq("categoria_id", categoriaId)
        .eq("torneo_id", torneoId),
      supabase
        .from("partidos")
        .select("torneo_id, categoria_id, local_id, visitante_id, goles_local, goles_visitante, estado, fecha_id, id, dia")
        .eq("categoria_id", categoriaId)
        .eq("torneo_id", torneoId)
        .order("fecha_id")
        .order("id"),
      isAnnual ? supabase.from("racha_inicial_torneo").select("club_id,ultimos_5")
        .eq("torneo_id", torneoId).eq("categoria_id", categoriaId) : { data: [] },
    ]);

    if (posicionesError) throw posicionesError;
    if (partidosError) throw partidosError;
    if (initialForm.error) throw initialForm.error;

    const tabla = new Map();
    const forms = formByClub(initialForm.data ?? []);
    const posicionPorClub = new Map((posiciones || []).map((posicion) => [posicion.club_id, posicion]));

    function asegurarClub(clubId) {
      if (!clubId || tabla.has(clubId)) return;
      tabla.set(clubId, {
        id: posicionPorClub.get(clubId)?.id,
        torneo_id: posicionPorClub.get(clubId)?.torneo_id,
        categoria_id: categoriaId,
        club_id: clubId,
        pts: 0,
        pj: 0,
        pg: 0,
        pe: 0,
        pp: 0,
        gf: 0,
        gc: 0,
        dif: 0,
        ultimos_5: [...(forms.get(clubId) ?? [])],
      });
    }

    for (const posicion of posiciones || []) {
      asegurarClub(posicion.club_id);
    }

    const matches = partidos || [];
    if (isAnnual) matches.sort(compareAnnualMatchDates);
    for (const partido of matches) {
      asegurarClub(partido.local_id);
      asegurarClub(partido.visitante_id);

      const seJugo = isMatchPlayed(partido) && hasCompleteScore(partido);
      if (!seJugo || !partido.local_id || !partido.visitante_id) continue;

      const local = tabla.get(partido.local_id);
      const visitante = tabla.get(partido.visitante_id);
      const golesLocal = Number(partido.goles_local);
      const golesVisitante = Number(partido.goles_visitante);

      local.pj += 1;
      visitante.pj += 1;
      local.gf += golesLocal;
      local.gc += golesVisitante;
      visitante.gf += golesVisitante;
      visitante.gc += golesLocal;

      if (golesLocal > golesVisitante) {
        local.pg += 1;
        local.pts += 3;
        local.ultimos_5.push("G");
        visitante.pp += 1;
        visitante.ultimos_5.push("P");
      } else if (golesLocal < golesVisitante) {
        visitante.pg += 1;
        visitante.pts += 3;
        visitante.ultimos_5.push("G");
        local.pp += 1;
        local.ultimos_5.push("P");
      } else {
        local.pe += 1;
        visitante.pe += 1;
        local.pts += 1;
        visitante.pts += 1;
        local.ultimos_5.push("E");
        visitante.ultimos_5.push("E");
      }
    }

    const rows = Array.from(tabla.values()).map((row) => ({
      ...row,
      torneo_id: torneoId,
      dif: row.gf - row.gc,
      ultimos_5: row.ultimos_5.slice(-5),
    }));
    const rowsExistentes = rows.filter((row) => row.id);
    const rowsNuevas = rows.filter((row) => !row.id);

    if (rowsExistentes.length > 0) {
      const { error } = await supabase.from("posiciones").upsert(rowsExistentes);
      if (error) throw error;
    }

    if (rowsNuevas.length > 0) {
      const { error } = await supabase.from("posiciones").insert(rowsNuevas);
      if (error) throw error;
    }
  }

  async function guardarPartido(id) {
    if (torneoId === null) {
      alert("No se puede guardar: falta configurar un torneo activo válido.");
      return;
    }
    setGuardando(true);
    const partido = getEditing(id);
    let matchStateUpdate;
    try {
      matchStateUpdate = buildMatchStateUpdate(partido);
    } catch (e) {
      alert("No se puede guardar: " + e.message);
      setGuardando(false);
      return;
    }

    const updates = {
      dia: partido.dia,
      arbitro: partido.arbitro,
      cancha: partido.cancha,
      ...matchStateUpdate,
    };

    const { error } = await supabase
      .from("partidos")
      .update(updates)
      .eq("id", id)
      .eq("torneo_id", torneoId);

    if (error) {
      alert("Error al guardar: " + error.message);
    } else {
      try {
        await recalcularPosiciones(categoria);
        setEditando((prev) => {
          const newState = { ...(prev || {}) };
          delete newState[id];
          return newState;
        });
        setModalOpen(false);
        setPartidoEditando(null);
        fetchPartidos();
      } catch (e) {
        alert("El partido se guardó, pero falló el recálculo de posiciones: " + e.message);
      }
    }
    setGuardando(false);
  }

  async function resetPartido(id) {
    if (torneoId === null) {
      alert("No se puede resetear: falta configurar un torneo activo válido.");
      return;
    }
    if (!confirm("¿Estás seguro de resetear este partido? Se borrará fecha, hora, resultado y cambiará a estado 'programado'.")) {
      return;
    }
    
    setGuardando(true);
    
    const { error } = await supabase
      .from("partidos")
      .update({
        dia: null,
        hora: null,
        arbitro: null,
        cancha: null,
        estado: "programado",
        goles_local: null,
        goles_visitante: null,
      })
      .eq("id", id)
      .eq("torneo_id", torneoId);

    if (error) {
      alert("Error al resetear: " + error.message);
    } else {
      try {
        await recalcularPosiciones(categoria);
        setEditando((prev) => {
          const newState = { ...(prev || {}) };
          delete newState[id];
          return newState;
        });
        setModalOpen(false);
        setPartidoEditando(null);
        fetchPartidos();
      } catch (e) {
        alert("El partido se reseteó, pero falló el recálculo de posiciones: " + e.message);
      }
    }
    setGuardando(false);
  }

  function iniciarEdicion(partido) {
    setEditando((prev) => ({
      ...(prev || {}),
      [partido.id]: { ...partido },
    }));
    setPartidoEditando(partido);
    setModalOpen(true);
  }

  function cerrarModal() {
    setModalOpen(false);
    setPartidoEditando(null);
    setEditando({});
  }

  function handleChange(field, value) {
    if (!partidoEditando) return;
    setEditando((prev) => ({
      ...(prev || {}),
      [partidoEditando.id]: {
        ...(prev?.[partidoEditando.id] || partidoEditando),
        [field]: value,
      },
    }));
  }

  const matches = allMatches[fechaActual] || [];

  if (torneoId === null) {
    return (
      <div className="p-4 text-center text-red-300" role="alert">
        No se puede administrar partidos: PUBLIC_ACTIVE_TORNEO_ID no contiene un ID canónico válido.
      </div>
    );
  }

  return (
    <div className="p-4">
      {/* Selector de categoría */}
      <div className="flex items-center justify-between mb-4">
        <select
          value={categoria}
          onChange={(e) => setCategoria(Number(e.target.value))}
          className="px-4 py-2 bg-green-950/30 border border-green-900/50 rounded-lg text-green-400 focus:outline-none focus:border-green-500 font-bold text-sm uppercase"
        >
          {CATEGORIAS.filter((cat) => !isAnnual || cat.id === 1).map((cat) => (
            <option key={cat.id} value={cat.id}>
              {cat.nombre.charAt(0).toUpperCase() + cat.nombre.slice(1)}
            </option>
          ))}
        </select>
        
        {/* Navegación de fechas */}
        <div className="flex items-center gap-2">
          <button
            onClick={() => setFechaActual((f) => Math.max(1, f - 1))}
            disabled={fechaActual === 1}
            className="w-8 h-8 flex items-center justify-center rounded-lg bg-green-900/40 text-green-400 hover:bg-green-400 hover:text-black transition-all cursor-pointer disabled:opacity-30"
          >
            ‹
          </button>

          <div className="relative">
            <div
              onClick={() => setDropdownOpen(!dropdownOpen)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-green-900/40 text-green-400 hover:bg-green-900/60 transition-all font-bold text-sm uppercase tracking-wide cursor-pointer"
            >
              Fecha {fechaActual}
              <svg
                className={`w-3 h-3 transition-transform ${dropdownOpen ? "rotate-180" : ""}`}
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={3}
                  d="M19 9l-7 7-7-7"
                />
              </svg>
            </div>

            {dropdownOpen && (
              <div className="absolute top-full left-1/2 -translate-x-1/2 mt-1 bg-[#143814] border border-green-900/60 rounded-lg shadow-xl z-50 overflow-y-auto max-h-60">
                {Array.from({ length: totalFechas }, (_, i) => i + 1).map(
                  (f) => (
                    <button
                      key={f}
                      onClick={() => {
                        setFechaActual(f);
                        setDropdownOpen(false);
                      }}
                      className={`block w-full px-6 py-1.5 text-left text-xs font-semibold whitespace-nowrap transition-colors ${
                        f === fechaActual
                          ? "bg-green-400 text-black"
                          : "text-green-400 hover:bg-green-900/40"
                      }`}
                    >
                      Fecha {f}
                    </button>
                  ),
                )}
              </div>
            )}
          </div>

          <button
            onClick={() => setFechaActual((f) => Math.min(totalFechas, f + 1))}
            disabled={fechaActual === totalFechas}
            className="w-8 h-8 flex items-center justify-center rounded-lg bg-green-900/40 text-green-400 hover:bg-green-400 hover:text-black transition-all cursor-pointer disabled:opacity-30"
          >
            ›
          </button>
        </div>
      </div>

      {loading ? (
        <p className="text-green-400 animate-pulse text-center py-8">Cargando...</p>
      ) : error ? (
        <p className="text-red-400 text-center py-8">Error: {error}</p>
      ) : matches.length === 0 ? (
        <p className="text-green-400 text-center py-8">No hay partidos</p>
      ) : (
        /* Partidos */
        <div className="space-y-2">
          {matches.map((match, i) => {
            const isLibre = match.visitante_id === null;
            const seJugo = isMatchPlayed(match);

            if (isLibre) {
              return (
                <div
                  key={i}
                  className="flex items-center gap-2 py-2 px-3 rounded-lg bg-green-950/20 border border-dashed border-green-900/30"
                >
                  <span className="text-[10px] text-green-700 font-mono w-10 shrink-0 text-center"></span>
                  <a
                    href={withTorneoParam(`/club/${slugify(match.local?.nombre || "")}`, torneoId)}
                    className="flex items-center gap-1.5 flex-1 justify-end min-w-0 hover:opacity-80"
                  >
                    {match.local?.nombre && (
                        <img
                          src={getEscudoPath(match.local.nombre)}
                          alt={match.local.nombre}
                          className="w-8 h-8 object-contain"
                        />
                    )}
                    <span className="truncate text-green-100 font-semibold text-right">
                      {match.local?.nombre}
                    </span>
                  </a>
                  <span className="text-green-700 font-bold text-sm"></span>
                  <span className="flex-1 text-left text-green-400 font-bold uppercase ">
                    LIBRE
                  </span>
                </div>
              );
            }

            return (
              <div
                key={i}
                className="flex items-center gap-2 py-2 px-3 rounded-lg bg-green-950/30 hover:bg-green-400/5 transition-colors"
              >
                <span className="text-[10px] text-green-700 font-mono w-16 shrink-0 text-left">
                  {seJugo ? (
                    <span>
                      {formatearFecha(match.dia) ? (
                        <span>{formatearFecha(match.dia)} <span className="font-bold text-green-400">JUGADO</span></span>
                      ) : (
                        <span className="font-bold text-green-400">JUGADO</span>
                      )}
                    </span>
                  ) : match.estado?.toLowerCase() === "suspendido" ? (
                    <span className="font-bold text-red-400">SUSP</span>
                  ) : match.estado && !["programado", "libre"].includes(match.estado.toLowerCase()) ? (
                    <span className="font-bold text-yellow-400 truncate text-[9px]">{match.estado}</span>
                  ) : (match.hora ? `${formatearFecha(match.dia) || "A DEFINIR"} - ${match.hora.slice(0, 5)}hs` : (formatearFecha(match.dia) || <span className="font-bold text-green-400">A DEFINIR</span>))}
                </span>
                <a
                  href={withTorneoParam(`/club/${slugify(match.local?.nombre || "")}`, torneoId)}
                  className="flex items-center gap-1.5 flex-1 justify-end min-w-0 hover:opacity-80"
                >
                  <span className="truncate text-green-100 font-semibold text-right">
                    {match.local?.nombre}
                  </span>
                  {match.local?.nombre && (
                        <img
                          src={getEscudoPath(match.local.nombre)}
                          alt={match.local.nombre}
                          className="w-6 h-6 object-contain"
                        />
                    )}
                </a>
                <div className="flex items-center gap-1 shrink-0 px-2">
                  {seJugo ? (
                    <>
                      <span className="font-black text-green-400 text-sm w-4 text-center">
                        {match.goles_local}
                      </span>
                      <span className="text-green-700">–</span>
                      <span className="font-black text-green-400 text-sm w-4 text-center">
                        {match.goles_visitante}
                      </span>
                    </>
                  ) : (
                    <span className="text-green-700 font-bold text-sm">vs</span>
                  )}
                </div>
                <a
                  href={withTorneoParam(`/club/${slugify(match.visitante?.nombre || "")}`, torneoId)}
                  className="flex items-center gap-1.5 flex-1 min-w-0 hover:opacity-80"
                >
                  {match.visitante?.nombre && (
                        <img
                          src={getEscudoPath(match.visitante.nombre)}
                          alt={match.visitante.nombre}
                          className="w-6 h-6 object-contain"
                        />
                    )}
                  <span className="truncate text-green-100 font-semibold">
                    {match.visitante?.nombre}
                  </span>
                </a>
                <button
                  onClick={() => iniciarEdicion(match)}
                  className="ml-2 px-3 py-1 bg-green-700 hover:bg-green-600 text-white text-xs font-medium rounded transition-colors shrink-0"
                >
                  Editar
                </button>
              </div>
            );
          })}
        </div>
      )}

      {/* Modal de edición */}
      {modalOpen && partidoEditando && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-4">
          <div className="bg-[#143814] border border-green-900/50 rounded-lg p-6 max-w-2xl w-full max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-4">
              <h2 className="text-green-400 font-bold text-lg">
                Editar Partido
              </h2>
              <button
                onClick={cerrarModal}
                className="text-green-400 hover:text-green-300 text-2xl"
              >
                ×
              </button>
            </div>
            
            <div className="mb-4 text-green-300 text-sm text-center">
              <span className="font-bold">{partidoEditando.local?.nombre}</span>
              {" vs "}
              <span className="font-bold">{partidoEditando.visitante?.nombre}</span>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Día
                </label>
                <input
                  type="text"
                  value={getEditing(partidoEditando.id)?.dia || partidoEditando.dia || ""}
                  onChange={(e) => handleChange("dia", e.target.value)}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                  placeholder="dd/mm"
                />
              </div>
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Hora
                </label>
                <input
                  type="time"
                  value={getEditing(partidoEditando.id)?.hora || partidoEditando.hora || ""}
                  onChange={(e) => handleChange("hora", e.target.value)}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                />
              </div>
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Estado
                </label>
                <select
                  value={getEditing(partidoEditando.id)?.estado || partidoEditando.estado || "programado"}
                  onChange={(e) => {
                    const nuevoEstado = e.target.value;
                    handleChange("estado", nuevoEstado);
                    if (nuevoEstado === "suspendido") {
                      handleChange("hora", "");
                      handleChange("goles_local", "");
                      handleChange("goles_visitante", "");
                    }
                  }}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                >
                  <option value="programado">Programado</option>
                  <option value="jugado">Jugado</option>
                  <option value="suspendido">Suspendido</option>
                  {partidoEditando.estado && !["programado", "jugado", "suspendido"].includes(String(partidoEditando.estado).toLowerCase()) && (
                    <option value={partidoEditando.estado}>{partidoEditando.estado}</option>
                  )}
                </select>
              </div>
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Árbitro
                </label>
                <input
                  type="text"
                  value={getEditing(partidoEditando.id)?.arbitro || partidoEditando.arbitro || ""}
                  onChange={(e) => handleChange("arbitro", e.target.value)}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                  placeholder="Nombre"
                />
              </div>
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Cancha
                </label>
                <input
                  type="text"
                  value={getEditing(partidoEditando.id)?.cancha || partidoEditando.cancha || ""}
                  onChange={(e) => handleChange("cancha", e.target.value)}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                  placeholder="Nombre"
                />
              </div>
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Goles Local
                </label>
                <input
                  type="number"
                  value={getEditing(partidoEditando.id)?.goles_local ?? partidoEditando.goles_local ?? ""}
                  onChange={(e) => handleChange("goles_local", e.target.value)}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                  placeholder="0"
                />
              </div>
              <div>
                <label className="block text-green-500 text-xs mb-1">
                  Goles Visitante
                </label>
                <input
                  type="number"
                  value={getEditing(partidoEditando.id)?.goles_visitante ?? partidoEditando.goles_visitante ?? ""}
                  onChange={(e) => handleChange("goles_visitante", e.target.value)}
                  className="w-full px-3 py-2 bg-green-950/50 border border-green-800 rounded text-white"
                  placeholder="0"
                />
              </div>
            </div>

            <div className="flex gap-2 mt-6">
              <button
                onClick={() => guardarPartido(partidoEditando.id)}
                disabled={guardando}
                className="flex-1 py-2 bg-green-600 hover:bg-green-500 text-black font-semibold rounded transition-colors disabled:opacity-50"
              >
                {guardando ? "Guardando..." : "Guardar"}
              </button>
              <button
                onClick={() => resetPartido(partidoEditando.id)}
                disabled={guardando}
                className="px-4 py-2 bg-red-600 hover:bg-red-500 text-white font-medium rounded transition-colors disabled:opacity-50"
              >
                Reset
              </button>
              <button
                onClick={cerrarModal}
                className="px-6 py-2 bg-gray-600 hover:bg-gray-500 text-white font-medium rounded transition-colors"
              >
                Cancelar
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
