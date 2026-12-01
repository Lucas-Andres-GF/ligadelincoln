begin;

do $$
begin
    if (select count(*) from pg_class
        where oid in ('public.torneos'::regclass, 'public.partidos'::regclass, 'public.posiciones'::regclass)
          and relrowsecurity) <> 3 then
        raise exception 'Expected row level security on existing tournament tables';
    end if;
end $$;

insert into public.torneos (id, nombre, slug, temporada, activo)
values (4, 'Campeón del Año 2026', 'campeon-del-ano-2026', 2026, false);

-- Fixture shared by Dep. Arenaza on December 1, 2026. Kickoff times are pending.
with fixture(fecha, dia, local, visitante, libre) as (
    values (1, date '2026-12-03', 10, 7, 6),
           (2, date '2026-12-06', 6, 10, 7),
           (3, date '2026-12-09', 7, 6, 10),
           (4, date '2026-12-13', 7, 10, 6),
           (5, date '2026-12-16', 10, 6, 7),
           (6, date '2026-12-20', 6, 7, 10)
)
insert into public.partidos (torneo_id, categoria_id, fecha_id, dia, local_id, visitante_id, estado)
select 4, 1, fecha, dia, local, visitante, 'programado' from fixture
union all
select 4, 1, fecha, dia, libre, null, 'libre' from fixture;

create table public.racha_inicial_torneo (
    torneo_id bigint not null references public.torneos(id),
    categoria_id integer not null references public.categorias(id),
    club_id bigint not null references public.clubes(id),
    ultimos_5 jsonb not null check (jsonb_typeof(ultimos_5) = 'array'),
    primary key (torneo_id, categoria_id, club_id)
);

revoke all on public.racha_inicial_torneo from public, anon, authenticated;
grant select on public.racha_inicial_torneo to anon, authenticated;
alter table public.racha_inicial_torneo enable row level security;
create policy racha_inicial_publica on public.racha_inicial_torneo
    for select to anon, authenticated using (true);

-- Keep the previous edition's closing form as an independent starting snapshot.
insert into public.racha_inicial_torneo (torneo_id, categoria_id, club_id, ultimos_5)
select 4, 1, pos.club_id, coalesce((to_jsonb(pos.ultimos_5) #>> '{}')::jsonb, '[]'::jsonb)
from public.posiciones as pos
join public.torneos as t on t.id = pos.torneo_id
where t.slug = 'primavera-verano-2026' and pos.categoria_id = 1 and pos.club_id in (6, 7, 10);

insert into public.posiciones (torneo_id, categoria_id, club_id, pts, pj, pg, pe, pp, gf, gc, dif, ultimos_5)
select 4, 1, club, 0, 0, 0, 0, 0, 0, 0, 0, pos.ultimos_5
from (values (6), (7), (10)) as participantes(club)
left join public.posiciones as pos on pos.club_id = club and pos.categoria_id = 1
    and pos.torneo_id = (select id from public.torneos where slug = 'primavera-verano-2026');

-- The existing site lists inactive tournaments. Hide this edition until publication.
create policy ocultar_anual_2026 on public.torneos as restrictive
    for select to anon, authenticated using (id <> 4);
create policy ocultar_anual_2026 on public.partidos as restrictive
    for select to anon, authenticated using (torneo_id <> 4);
create policy ocultar_anual_2026 on public.posiciones as restrictive
    for select to anon, authenticated using (torneo_id <> 4);
create policy ocultar_anual_2026 on public.racha_inicial_torneo as restrictive
    for select to anon, authenticated using (torneo_id <> 4);

commit;
