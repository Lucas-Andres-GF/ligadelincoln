begin;

drop policy ocultar_anual_2026 on public.torneos;
drop policy ocultar_anual_2026 on public.partidos;
drop policy ocultar_anual_2026 on public.posiciones;
drop policy ocultar_anual_2026 on public.racha_inicial_torneo;

commit;
