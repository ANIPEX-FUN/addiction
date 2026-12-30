import {writeFileSync} from 'node:fs'
const names = {overview:'Обзор',apex:'Apex',addiction:'Addiction · API и очереди',databases:'Базы данных',infra:'Инфраструктура',alerts:'Оповещения',audience:'Аудитория',catalog:'Каталог',workers:'Источники и задачи',storage:'PostgreSQL и Redis · детали'}
const ds = {type:'prometheus',uid:'prometheus'}
const project='project=~"$project"', service='service=~"$service"'
const label='{{project}} · {{service}}', store='{{project}} · {{store}}'
const rate=x=>'rate('+x+'[$__rate_interval])'
const sum=(x,by='project,service')=>'sum by ('+by+') ('+rate(x)+')'
const q=(v,x,by='project,service')=>'histogram_quantile('+v+', '+sum(x,'le,'+by)+')'
const alerts='ALERTS{alertstate="firing"}'
const boards={}
let panels,y,x
function board(key,filters=[]){
  panels=[]; x=y=0
  boards[key]={uid:'unified-'+key,title:'Apex + Addiction · '+names[key],tags:['platform',key],
    schemaVersion:39,version:1,timezone:'browser',refresh:'10s',time:{from:'now-30m',to:'now'},panels,
    links:[...Object.entries(names).filter(([k])=>k!==key).map(([k,title])=>({type:'link',title,url:'/d/unified-'+k,keepTime:true})),
      {type:'link',title:'Addiction · оригинал',url:'/d/addiction-overview',keepTime:true}],
    templating:{list:filters.map(name=>{
      const query='label_values(up{project=~"'+(['addiction','apex'].includes(key)?key:name==='service'?'$project':'apex|addiction')+'"}, '+name+')'
      return {name,label:name==='project'?'Проект':name==='instance'?'Экземпляр':'Сервис',type:'query',datasource:ds,query:{query,refId:'var-'+name},definition:query,refresh:1,multi:true,includeAll:true,allValue:'.+',current:{text:'All',value:'$__all',selected:true}}
    })}}
}
function row(title){
  if(x)throw Error(title)
  panels.push({type:'row',title,id:panels.length+1,gridPos:{x:0,y:y++,w:24,h:1},collapsed:false,panels:[]})
}
function panel(title,unit,expr,legend,w=12,kind='timeseries',bad){
  const stat=kind==='stat',h=stat?4:8
  const queries=typeof expr==='string'?[[expr,legend]]:expr
  const thresholds={mode:'absolute',steps:[{color:bad?'green':'blue',value:null},...(bad?[{color:'red',value:bad}]:[])]}
  panels.push({type:kind,title,datasource:ds,id:panels.length+1,gridPos:{x,y,w,h},
    targets:queries.map(([expr,legendFormat],i)=>({expr,legendFormat,refId:String.fromCharCode(65+i),datasource:ds,range:!stat,instant:stat})),
    fieldConfig:{defaults:{unit,min:0,thresholds,color:{mode:stat?'thresholds':'palette-classic'},...(stat?{}:{custom:{fillOpacity:12,lineWidth:2,showPoints:'never',spanNulls:false}})},overrides:[]},
    options:stat?{reduceOptions:{calcs:['lastNotNull'],values:false},colorMode:'background',graphMode:'none',textMode:'value'}:
      {legend:{displayMode:'table',placement:'bottom',calcs:['lastNotNull','max'],showLegend:true},tooltip:{mode:'multi',sort:'desc'}}})
  x+=w;if(x===24){y+=h;x=0}
}
function stat(t,e,u='short',b){panel(t,u,e,t,6,'stat',b)}
const f=project+','+service
const calls='apex_requests_total{'+f+'}', http='http_requests_total{'+f+'}'
const all=sum(calls)+' or '+sum(http)
const errors=sum('apex_requests_total{'+f+',status="5xx"}')+' or '+sum('http_requests_total{'+f+',status=~"5.."}')
board('overview',['project','service'])
stat('Целей доступно','sum(up{'+f+'})')
stat('Целей недоступно','sum(1-up{'+f+'})','short',1)
stat('Запросов в секунду','sum('+all+')','reqps')
stat('Ошибки 5xx / с','sum('+errors+') or vector(0)','reqps',0.01)
row('Трафик и качество ответов')
panel('Запросы по сервисам','reqps',all,label)
panel('Время ответа · p95','s',q(.95,'apex_duration_seconds_bucket{'+f+'}')+' or '+q(.95,'http_request_duration_seconds_bucket{'+f+'}'),label)
panel('Ошибки 5xx','reqps','('+errors+') or (0 * ('+all+'))',label)
panel('Доступность целей','percentunit','avg by (project,service) (up{'+f+'})',label)
row('Зависимости и оповещения · все сервисы')
panel('Проверки · 1 = доступно','short','stack_available{'+project+'}','{{project}} · {{component}}')
panel('Оповещения по всей платформе','short','count by (alertname,alertstate) (ALERTS) or vector(0)','{{alertstate}} · {{alertname}}')
row('Apex · сегодня по UTC и последние 24 часа')
stat('Заходили за 24 часа','apex_product_seen_24h')
stat('Зрителей сегодня','apex_product_viewers_today')
stat('Смотрели сегодня','apex_product_watch_today_seconds','s')
stat('Новые комментарии за сутки','apex_product_comments_24h')
row('Addiction · наполнение и обработка')
stat('Тайтлы','addiction_catalog_titles')
stat('Эпизоды','addiction_catalog_episodes')
stat('Обновлено тайтлов за сутки','addiction_catalog_changed_24h')
stat('Dead · обновлены за час','sum(addiction_tasks_dead_1h)','short',1)
panel('Очередь по источникам','short','addiction_tasks_queued','{{source}}')
panel('Срок актуальности истёк','short','addiction_freshness_expired','{{source}}')
row('Ресурсы · обе системы')
panel('Базы данных','bytes','stack_pg_size_bytes','{{project}}')
panel('Память Redis','bytes','stack_redis_used_memory',store)
panel('CPU и RAM · Kiri','percentunit',[['1 - '+rate('kiri_cpu_idle_ticks_total')+' / '+rate('kiri_cpu_ticks_total'),'CPU'],['1 - kiri_MemAvailable_bytes / kiri_MemTotal_bytes','RAM']])
panel('Возраст агрегатов · обновление раз в минуту','s','time() - stack_snapshot_timestamp_seconds','{{project}}')
board('apex',['service'])
const a=n=>'apex_'+n+'{'+service+'}'
stat('Сервисы доступны','sum(up{project="apex",'+service+'})')
stat('Активные запросы','sum('+a('active_requests')+')')
stat('Тайтлы в индексе','apex_indexed')
stat('Готовность индекса','apex_indexed / apex_index_total','percentunit')
row('HTTP · API, Web, Media, Images и HEVC')
panel('Трафик','reqps',sum(a('requests_total')),'{{service}}')
panel('Коды ответа и обрывы','reqps',sum(a('requests_total'),'status'),'{{status}}')
for(const v of [.5,.95,.99])panel('Время ответа · p'+v*100,'s',q(v,a('duration_seconds_bucket')),'{{service}}',8)
row('Node.js')
panel('CPU · ядра','short',rate(a('cpu_seconds_total')),'{{service}}')
panel('Память RSS','bytes','apex_memory_bytes{area="rss",'+service+'}','{{service}}')
panel('Задержка цикла событий · p99','s',a('event_loop_p99_seconds'),'{{service}}')
panel('Время работы','s',a('uptime_seconds'),'{{service}}')
row('Рекомендации и каталог · весь Apex')
panel('Индекс рекомендаций','short',[['apex_indexed','Готово'],['apex_index_total','Всего']])
panel('Кэш ранжирования','ops',['hits','misses','evictions'].map(k=>[rate('rank_cache_'+k),k]))
panel('Кэш ранжирования · размер','bytes','rank_cache_bytes','Кэш')
panel('Оценка числа строк PostgreSQL','short','apex_rows{table=~"user|session|comments|episode_views|recommendation_events|ranking_runs"}','{{table}}')
board('addiction',['instance'])
const i='instance=~"$instance"'
const ad=n=>n+'{'+i+'}'
row('API · стабильные версии и canary')
panel('Трафик по репликам','reqps',sum(ad('http_requests_total'),'instance'),'{{instance}}')
panel('Ответы по статусу','reqps',sum(ad('http_requests_total'),'status'),'{{status}}')
panel('Медленные маршруты · p99','s','topk(10,'+q(.99,ad('http_request_duration_seconds_bucket'),'route')+')','{{route}}')
panel('Чтение кэша','ops',sum(ad('cache_reads_total'),'layer,result'),'{{layer}} · {{result}}')
row('Воркеры и внешние источники')
panel('Размер очереди','short','max by(source) ('+ad('queue_depth')+')','{{source}}')
panel('Возраст очереди','s','max by(source) ('+ad('queue_age_seconds')+')','{{source}}')
panel('Задачи по состоянию','ops',sum(ad('jobs_total'),'state'),'{{state}}')
panel('Вызовы источников','reqps',sum(ad('upstream_requests_total'),'source,result'),'{{source}} · {{result}}')
panel('Время выполнения задач · p95','s',q(.95,ad('job_duration_seconds_bucket'),'source'),'{{source}}')
panel('Доступность реплик','short','up{project="addiction",'+i+'}','{{instance}}')
board('databases',['project'])
const db=n=>'stack_pg_'+n+'{'+project+'}'
const redis=n=>'stack_redis_'+n+'{'+project+'}'
row('PostgreSQL')
for (const [title,key,unit] of [['Размер базы','size_bytes','bytes'],['Подключения','numbackends','short'],['Ожидание блокировки','waiting','short'],['Взаимоблокировки за 15 мин','deadlocks','short']])
  panel(title,unit,key==='deadlocks'?'increase('+db(key)+'[15m])':db(key),'{{project}}')
panel('Транзакции','ops',['xact_commit','xact_rollback'].map(k=>[rate(db(k)),'{{project}} · '+k]))
panel('Попадания в буферный кэш','percentunit',rate(db('blks_hit'))+' / ('+rate(db('blks_hit'))+' + '+rate(db('blks_read'))+')','{{project}}')
row('Redis · кэш и постоянное состояние')
panel('Память','bytes',[[redis('used_memory'),store],[redis('maxmemory')+' > 0',store+' · лимит']])
panel('Команды','ops',rate(redis('total_commands_processed')),store)
panel('Клиенты','short',redis('connected_clients'),store)
panel('Доля попаданий','percentunit',rate(redis('keyspace_hits'))+' / ('+rate(redis('keyspace_hits'))+' + '+rate(redis('keyspace_misses'))+')',store)
panel('Вытеснения и истечения','ops',['evicted_keys','expired_keys'].map(k=>[rate(redis(k)),store+' · '+k]))
panel('Заблокированные клиенты','short',redis('blocked_clients'),store)
board('infra')
stat('CPU · Kiri','1 - '+rate('kiri_cpu_idle_ticks_total')+' / '+rate('kiri_cpu_ticks_total'),'percentunit',.9)
stat('RAM доступно','kiri_MemAvailable_bytes','bytes')
stat('Диск свободно','kiri_disk_free_bytes','bytes')
stat('Целей Prometheus','count(up)')
row('Linux VM · общие ресурсы')
panel('CPU занят','percentunit','1 - '+rate('kiri_cpu_idle_ticks_total')+' / '+rate('kiri_cpu_ticks_total'),'Kiri')
panel('RAM и диск · занято','percentunit',[['1 - kiri_MemAvailable_bytes / kiri_MemTotal_bytes','RAM'],['1 - kiri_disk_free_bytes / kiri_disk_bytes','Диск']])
row('Контейнеры Node.js · Apex')
panel('Сеть','Bps',rate('apex_network_bytes_total'),'{{service}} · {{direction}}')
panel('Дисковые операции','Bps',rate('apex_io_bytes_total'),'{{service}} · {{operation}}')
row('Prometheus · оба проекта')
panel('Длительность опроса · топ 10','s','topk(10,scrape_duration_seconds)','{{instance}}')
panel('Метрик за опрос','short','sum by (job) (scrape_samples_scraped)','{{job}}')
panel('Активные временные ряды','short','prometheus_tsdb_head_series','Ряды')
panel('Память Prometheus','bytes','process_resident_memory_bytes{job="prometheus"}','RSS')
row('Linux · нагрузка и память')
panel('Средняя нагрузка','short','kiri_load','{{minutes}} мин')
panel('Память для файлов и ядра','bytes',['Cached','Buffers','Dirty','Writeback','Slab'].map(k=>['kiri_'+k+'_bytes',k]))
panel('Swap','bytes',[['kiri_SwapTotal_bytes','Всего'],['kiri_SwapTotal_bytes - kiri_SwapFree_bytes','Занято']])
panel('Длительность опроса сборщиков','s','scrape_duration_seconds{service="metrics"}','{{project}}')
board('alerts')
stat('Активны','count('+alerts+') or vector(0)','short',1)
stat('Ожидают подтверждения','count(ALERTS{alertstate="pending"}) or vector(0)','short',1)
stat('Нет ответа','sum(1-up)','short',1)
stat('Сбои зависимостей','sum(1-stack_available)','short',1)
panel('Активные правила и объекты','short',alerts+' or vector(0)','{{alertname}} {{project}} {{service}} {{component}} {{route}} {{source}} {{instance}}',24)
panel('Правила в ожидании','short','ALERTS{alertstate="pending"} or vector(0)','{{alertname}} {{route}} {{source}} {{instance}}',24)
panel('Сбои сбора','short','1-up','{{instance}}')
panel('Сбои зависимостей','short','1-stack_available','{{project}} · {{component}}')
const prod=k=>'apex_product_'+k
const cat=k=>'addiction_catalog_'+k
function group(title,prefix,items,unit='short',w=12){
  panel(title,unit,Object.entries(items).map(([k,v])=>[prefix(k),v]),'',w)
}
board('audience')
stat('Аккаунты',prod('users'))
stat('Регистрации за сутки',prod('signups_24h'))
stat('Заходили за 5 минут',prod('seen_5m'))
stat('Зрителей сегодня',prod('viewers_today'))
row('Активность по последнему посещению профиля')
group('Посещали за период',prod,{seen_5m:'5 минут',seen_24h:'24 часа',seen_7d:'7 дней',seen_30d:'30 дней'})
group('Авторизация',prod,{valid_sessions:'Действующие сессии',signed_in_users:'Аккаунты с сессией',profiles:'Профили'})
row('Просмотры участников · календарные дни PostgreSQL · UTC')
stat('Смотрели сегодня',prod('watch_today_seconds'),'s')
stat('Смотрели вчера',prod('watch_yesterday_seconds'),'s')
stat('За 7 дней',prod('watch_7d_seconds'),'s')
stat('Зрителей за 7 дней',prod('viewers_7d'))
group('Уникальные эпизоды',prod,{episodes_today:'Сегодня',episodes_7d:'За 7 дней'})
panel('Среднее время на зрителя','s',[[prod('watch_today_seconds')+' / ('+prod('viewers_today')+' > 0)','Сегодня'],[prod('watch_7d_seconds')+' / ('+prod('viewers_7d')+' > 0)','За 7 дней']])
row('Сообщество и уведомления')
group('Обсуждения',prod,{comments:'Комментарии',comments_24h:'Новые за сутки',reports:'Жалобы',reactions:'Реакции'})
group('Действия участников',prod,{ratings:'Оценки',subscriptions:'Подписки',segments:'Сегменты',segment_votes:'Голоса за сегменты'})
group('Уведомления',prod,{unread:'Не прочитаны',telegram_enabled:'Telegram включён',telegram_pending:'В очереди',telegram_retries:'Повторные попытки'})
group('Ожидают пересчёта',prod,{stats_due:'Статистика',genres_due:'Жанры',ratings_due:'Рейтинги'})
row('Персонализация')
group('Рекомендации',prod,{consents:'Согласия',events_24h:'События за сутки',slates_24h:'Подборки за сутки',training_runs:'Запуски обучения'})
panel('С последнего обучения','s','time() - '+prod('last_training_seconds'),'Возраст')
board('catalog')
stat('Тайтлы',cat('titles'))
stat('Эпизоды',cat('episodes'))
stat('Переводы',cat('translations'))
stat('Видеоисточники','sum(addiction_video_streams)')
row('Пополнение каталога')
stat('Новые за сутки',cat('new_24h'))
stat('Изменены за сутки',cat('changed_24h'))
stat('Обновления за сутки',cat('updates_24h'))
stat('В расписании на 7 дней',cat('premieres_7d'))
group('Статус тайтлов',cat,{released:'Вышли',ongoing:'Выходят',announced:'Анонсы'})
group('Неполные карточки',cat,{missing_poster:'Без постера',missing_description:'Без описания',missing_year:'Без года'})
const source='{{source}}'
function bySource(rows){
  for(const [title,key,unit='short'] of rows)panel(title,unit,'addiction_'+key,source)
}
row('Доступность видео по провайдерам')
bySource([['Тайтлы с видео','video_titles'],['Всего видеозаписей','video_streams'],['В статусе ready','video_ready'],['Истёк срок ссылки','video_expired'],['Добавлены за сутки','video_new_24h']])
panel('Доля ready','percentunit','addiction_video_ready / addiction_video_streams',source)
row('Свежесть данных и архив')
bySource([['Свежие записи','freshness_fresh'],['Устарели, но ещё разрешены','freshness_stale'],['Срок истёк','freshness_expired'],['Последнее обновление с ошибкой','freshness_errors'],['Снимки ответов','archive_snapshots'],['Размер полезной нагрузки','archive_bytes','bytes'],['Снимки с HTTP 4xx и 5xx','archive_errors'],['Снимки с истёкшим сроком','archive_expired']])
board('workers')
stat('В работе','sum(addiction_tasks_running)')
stat('Ожидают запуска','sum(addiction_tasks_due)')
stat('Выполнено за час','sum(addiction_tasks_done_1h)')
stat('Dead · обновлены за час','sum(addiction_tasks_dead_1h)','short',1)
row('Задачи по источникам · PostgreSQL')
bySource([['В очереди, включая отложенные','tasks_queued'],['Можно запускать сейчас','tasks_due'],['В работе','tasks_running'],['Заблокированы более 15 минут','tasks_locked_15m'],['Состояние failed','tasks_failed'],['Состояние dead · накоплено','tasks_dead'],['Выполнены за час','tasks_done_1h'],['Состояние dead · обновлены за час','tasks_dead_1h']])
row('Доступность и ограничения')
bySource([['Включён в конфигурации','source_enabled'],['Защитная блокировка активна','source_circuit_open'],['Параллельные запросы · лимит','source_concurrency'],['Запросов в секунду · лимит','source_rate_limit_rps','reqps']])
panel('С последнего успеха','s','time() - addiction_source_last_success_seconds',source)
panel('Время ответа источников · p95','s',q(.95,'upstream_latency_seconds_bucket','source'),source)
panel('Запросы по результату','reqps',sum('upstream_requests_total','result'),'{{result}}')
panel('Выполнение по типу задачи','ops','topk(12,'+sum('jobs_total','kind')+')','{{kind}}')
board('storage',['project'])
row('PostgreSQL · сессии и блокировки')
function series(title,fn,keys,unit='short',transform=k=>k){
  const tag=fn===db?'{{project}}':store
  panel(title,unit,keys.split(' ').map(k=>[transform(fn(k)),tag+' · '+k]))
}
series('Активные и простаивающие в транзакции',db,'active idle_tx')
series('Возраст старейшей транзакции',db,'oldest_tx_seconds','s')
panel('Доля занятых подключений','percentunit',db('numbackends')+' / '+db('max_connections'),'{{project}}')
panel('Время работы PostgreSQL','s','time() - '+db('started_seconds'),'{{project}}')
series('Новые сессии',db,'sessions','ops',rate)
series('Неожиданные завершения сессий',db,'sessions_abandoned sessions_fatal sessions_killed','ops',rate)
row('PostgreSQL · чтение и запись')
series('Изменения строк',db,'tup_inserted tup_updated tup_deleted','ops',rate)
series('Чтение строк',db,'tup_returned tup_fetched','ops',rate)
series('Сканирования таблиц и индексов',db,'seq_scans index_scans','ops',rate)
series('Мёртвые версии строк · оценка',db,'dead_rows')
series('Автообслуживание за час',db,'autovacuums analyzes','short',v=>'increase('+v+'[1h])')
series('Временные файлы',db,'temp_bytes','Bps',rate)
row('Redis · расход памяти')
series('Память процесса и пик аллокатора',redis,'used_memory_rss used_memory_peak','bytes')
series('Данные и служебные структуры',redis,'used_memory_dataset used_memory_overhead','bytes')
series('Коэффициент фрагментации',redis,'mem_fragmentation_ratio allocator_frag_ratio')
series('Максимальные буферы клиентов',redis,'client_recent_max_input_buffer client_recent_max_output_buffer','bytes')
row('Redis · сеть и нагрузка')
series('Трафик',redis,'total_net_input_bytes total_net_output_bytes','Bps',rate)
series('CPU · ядра',redis,'used_cpu_sys used_cpu_user','short',rate)
series('Подключения',redis,'total_connections_received rejected_connections','ops',rate)
series('Ответы с ошибками',redis,'total_error_replies','ops',rate)
series('Подписки Pub/Sub',redis,'pubsub_channels pubsub_patterns')
series('Время работы Redis',redis,'uptime_in_seconds','s')
series('Изменений с сохранения RDB',redis,'rdb_changes_since_last_save')
series('AOF включён',redis,'aof_enabled')
for(const dashboard of Object.values(boards)){
  writeFileSync(new URL('./dashboards/'+dashboard.uid+'.json',import.meta.url),JSON.stringify(dashboard,null,2)+'\n')
}
