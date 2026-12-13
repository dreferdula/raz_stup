\set ON_ERROR_STOP on
-- тестовые данные
INSERT INTO users (email) VALUES ('test@example.com');
INSERT INTO goals (user_id,title,weeks,hours_per_day,level,days_off) SELECT id,'Запустить Telegram-канал',12,1.5,'Новичок','{0}' FROM users;
INSERT INTO strategies (goal_id,position,name,stages,weeks,load,score) SELECT id,1,'Взаимный пиар','{Упаковка,Запас постов}',12,2,8 FROM goals;
UPDATE goals SET chosen_strategy_id=(SELECT id FROM strategies);
INSERT INTO stages (goal_id,position,title) SELECT id,1,'Упаковка канала' FROM goals;
INSERT INTO tasks (stage_id,position,title,minutes,impact,difficulty,trains) SELECT id,1,'Отправить предложения 10 авторам',45,9,'mid','первым писать незнакомым людям' FROM stages;
INSERT INTO tasks (stage_id,position,title,minutes,impact) SELECT id,2,'Посмотреть 10 каналов',90,7 FROM stages;
-- план на позавчера и вчера, сделана одна задача
INSERT INTO planned_items (goal_id,day,task_id) SELECT g.id,current_date-2,t.id FROM goals g, tasks t;
INSERT INTO planned_items (goal_id,day,task_id) SELECT g.id,current_date-1,t.id FROM goals g, tasks t WHERE t.position=2;
INSERT INTO task_completions (task_id,done_on,was_planned,xp) SELECT id,current_date-2,true,35 FROM tasks WHERE position=1;
\echo '--- переносы (ожидается 2 переноса задачи «Посмотреть 10 каналов»):'
SELECT t.title, count(*) AS slips FROM slips s JOIN tasks t ON t.id=s.task_id GROUP BY t.title;
\echo '--- прогресс по слабой стороне:'
SELECT tr.trains, count(*) AS done FROM task_completions c JOIN tasks tr ON tr.id=c.task_id WHERE tr.trains IS NOT NULL GROUP BY tr.trains;
\echo '--- проверка ограничений:'
DO $$ BEGIN
  BEGIN INSERT INTO tasks (stage_id,position,title,minutes,impact) SELECT id,3,'x',600,5 FROM stages; RAISE EXCEPTION 'FAIL minutes';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok: minutes > 240 отклонено'; END;
  BEGIN UPDATE goals SET days_off='{0,1,2,3,4,5,6}'; RAISE EXCEPTION 'FAIL days_off';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok: 7 выходных отклонено'; END;
  BEGIN INSERT INTO users (display_name) VALUES ('без входа'); RAISE EXCEPTION 'FAIL login';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok: пользователь без email и Telegram отклонён'; END;
  BEGIN INSERT INTO strategies (goal_id,position,name,weeks,load,score) SELECT id,2,'x',4,2,15 FROM goals; RAISE EXCEPTION 'FAIL score';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok: оценка 15 отклонена'; END;
END $$;
\echo '--- удаление пользователя (GDPR) удаляет всё каскадом:'
DELETE FROM users;
SELECT (SELECT count(*) FROM goals) goals,(SELECT count(*) FROM tasks) tasks,(SELECT count(*) FROM task_completions) completions,(SELECT count(*) FROM planned_items) planned;
