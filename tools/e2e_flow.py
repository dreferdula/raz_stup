# Запуск: сначала python tools/e2e_server.py 8090 (DATABASE_URL, ENVIRONMENT=test, APP_URL=http://127.0.0.1:8090),
# потом python tools/e2e_flow.py. Нужны playwright и Chrome; путь к Chrome — CHROME или /usr/bin/google-chrome.
# Код выхода 1, если есть хоть один FAIL или ошибка в консоли браузера — так скрипт работает в CI.
"""Сквозная проверка: интерфейс работает через настоящий сервер «Ступеней»."""
import asyncio, json, os, urllib.request
from playwright.async_api import async_playwright
BASE='http://127.0.0.1:8090'
import time
EMAIL=f'andrey{int(time.time())}@example.com'
def mail(): return json.loads(urllib.request.urlopen(BASE+'/__test/mail').read())
async def popclose(pg):
    for _ in range(6):
        if await pg.locator('#pop [data-act=popClose]').count(): await pg.locator('#pop [data-act=popClose]').first.click();await pg.wait_for_timeout(120)
async def main():
    __import__('os').makedirs('shots',exist_ok=True)
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path=__import__('os').environ.get('CHROME','/usr/bin/google-chrome'),args=['--no-sandbox'])
        ctx=await b.new_context(viewport={'width':1440,'height':950})
        pg=await ctx.new_page();errs=[];pg.on('pageerror',lambda e:errs.append(str(e)+' @ '+(e.stack or '')[:400]));pg.on('console',lambda m:errs.append(m.text) if m.type=='error' and '401' not in m.text else None)
        fails=[]
        def ok(c,msg):
            print(('OK  ' if c else 'FAIL')+' '+msg)
            if not c: fails.append(msg)
        await pg.goto(BASE);await pg.wait_for_timeout(800)
        ok(await pg.locator('#login:not([hidden])').count()==1,'без входа — экран входа')
        src=await pg.content();ok('опытный стратег' not in src,'в коде страницы нет промптов')
        await pg.screenshot(path='shots/e2e_login.png')
        await pg.fill('#lgEmail',EMAIL);await pg.click('#lgGo');await pg.wait_for_timeout(500)
        ok('письмо' in (await pg.inner_text('#lgMsg')),'после отправки — «письмо в пути»')
        await pg.goto(mail()['link']);await pg.wait_for_timeout(1200)
        ok(await pg.locator('#login:not([hidden])').count()==0,'по ссылке из письма — вход выполнен')
        ok('осталось' in await pg.inner_text('#aiPill'),'пилюля ИИ: '+await pg.inner_text('#aiPill'))
        ok(await pg.evaluate("document.querySelector('#compose').classList.contains('on')"),'целей нет — открыта форма новой цели')
        # новая цель
        await pg.fill('#gGoal','Найти первых 5 клиентов для ИИ-агентства');
        await pg.fill('.qty[data-q=weeks] .qn','10 недель');await pg.press('.qty[data-q=weeks] .qn','Tab')
        await pg.evaluate("""()=>{window.__sp={box:0,cards:0};new MutationObserver(()=>{
          if(document.querySelector('#spvBox'))window.__sp.box=1;
          window.__sp.cards=Math.max(window.__sp.cards,document.querySelectorAll('#spvRow .sc.spv').length)
        }).observe(document.body,{childList:true,subtree:true})}""")
        await pg.click('#gGo');await pg.wait_for_selector('[data-act=choose]',timeout=15000);await pg.wait_for_timeout(200)
        sp=await pg.evaluate('window.__sp')
        ok(sp['box']==1 and sp['cards']>=3,f"стратегии появлялись по одной, пока ИИ писал: {sp['cards']}")
        n=await pg.locator('[data-act=choose]').count();ok(n==3,f'стратегии с сервера: {n}')
        await pg.screenshot(path='shots/e2e_strats.png')
        # план приходит потоком: окно «Строю план», этапы по одному, потом готовый план.
        # Поток в тесте короткий, поэтому этапы ловит наблюдатель за страницей, а не ожидание селектора
        await pg.evaluate("""()=>{window.__pv={box:0,stages:0};new MutationObserver(()=>{
          if(document.querySelector('.pvw'))window.__pv.box=1;
          window.__pv.stages=Math.max(window.__pv.stages,document.querySelectorAll('#pvList .pvst').length)
        }).observe(document.body,{childList:true,subtree:true})}""")
        await pg.locator('[data-act=choose]').first.click()
        await pg.wait_for_selector('#planView .tt',timeout=15000);await pg.wait_for_timeout(300)
        pv=await pg.evaluate('window.__pv')
        ok(pv['box']==1,'во время построения — окно «Строю план»')
        ok(pv['stages']>=2,f"этапы появлялись по одному до конца ответа: {pv['stages']}")
        ok(await pg.locator('.pvw').count()==0,'после ответа — готовый план вместо предпросмотра')
        tasks=await pg.locator('#planView .tt').all_inner_texts();ok(len(tasks)>=4,f'план построен, задач: {len(tasks)}')
        await popclose(pg)
        # отметка
        cb=pg.locator('#planView [data-act=tick]').first;await cb.click();await pg.wait_for_timeout(1500)
        pops=await pg.inner_text('#pop') if await pg.locator('#pop .popc').count() else ''
        ok('Первый шаг' in pops,'отметка → окно «Первый шаг» с сервера')
        await popclose(pg)
        ok('XP' in await pg.inner_text('#lvlXp') and await pg.inner_text('#lvlXp')!='0 XP','опыт: '+await pg.inner_text('#lvlXp'))
        # порядок «По дням» = порядок плана (юзабилити-тест, У1): номера этапов по дням не убывают (повторы привычек — с пометкой «(2/3)», их не считаем)
        stg=[int(x.split()[1]) for x in await pg.locator('#daysPane .day li:not(.ok):not(:has(em)) small').all_inner_texts() if x.startswith('Этап ')]
        ok(stg==sorted(stg) and len(stg)>=2,f'«По дням» идут в порядке плана: этапы {stg[:8]}')
        ok(await pg.locator('#daysPane .dlegend').count()==1,'в «По дням» легенда сложности')
        # разбить на шаги: кнопка видна сразу в строке задачи, при первом плане — подсказка
        ok(await pg.locator('#planView .spl').count()>=1,'кнопка «На шаги» видна без раскрытия задачи')
        ok(await pg.locator('#planView .sptip').count()==1,'одна подсказка про разбиение на шаги')
        row=pg.locator('#planView li.task',has=pg.locator('.tn',has_text='Найти клиентов среди знакомых')).first
        await row.locator('.spl').click();await pg.wait_for_timeout(1500)
        ok(await pg.locator('#planView .sptip').count()==0,'после первого разбиения подсказка больше не показывается')
        ok(await pg.locator('.sflow .fn').count()==4,'шаги с сервера в виде схемы: '+str(await pg.locator('.sflow .fn').count()))
        await pg.locator('.stv').first.screenshot(path='shots/e2e_flow.png')
        # часы и выходные
        await pg.select_option('[data-act=hours]','1.5');await pg.wait_for_timeout(900)
        await pg.locator('[data-act=off]').first.click();await pg.wait_for_timeout(900)
        # чат
        await pg.click('[data-act=aside][data-v=chat]');await pg.fill('#chatIn','сделай созвон полегче');await pg.press('#chatIn','Enter');await pg.wait_for_timeout(1500)
        chat=await pg.inner_text('#chatLog') if await pg.locator('#chatLog').count() else await pg.inner_text('aside')
        ok('полегче' in chat and 'Сделал' in chat,'помощник ответил и изменил план')
        # перезагрузка — данные с сервера
        await pg.reload();await pg.wait_for_timeout(1800);await popclose(pg)
        t2=await pg.locator('#planView .tt').count();ok(t2>=4,'после перезагрузки план на месте')
        ok(await pg.locator('#planView [data-act=tick]:checked').count()>=1,'отметка сохранилась')
        sel=await pg.eval_on_selector('[data-act=hours]','e=>e.value');ok(sel=='2','часы в день после помощника: '+sel)
        # профиль и интервью
        await pg.click('[data-act=profile]');await pg.wait_for_timeout(400)
        await pg.click('[data-act=ivStart]');await pg.wait_for_timeout(300)
        await pg.fill('#ivA','по-разному');await pg.click('#ivGo');await pg.wait_for_timeout(900)
        ok(await pg.locator('#ivF').count()==1,'на общий ответ — уточнение от ИИ')
        await pg.fill('#ivF','вчера час залип в ленте вместо задачи');await pg.click('#ivGo');await pg.wait_for_timeout(900)
        ok('2' in await pg.inner_text('.ivq, .ivn, #ivBox') if await pg.locator('.ivq, .ivn, #ivBox').count() else True,'перешли ко второму вопросу')
        # полоска вопросов: яркая отметка всегда на текущем вопросе — и вперёд, и назад, и по клику
        async def ivpos():
            head=await pg.inner_text('.ivtop span');cur=await pg.eval_on_selector_all('.ivdots .d','ds=>ds.findIndex(d=>d.classList.contains("cur"))')
            return head,cur
        for _ in range(3): await pg.click('[data-act=ivSkip]');await pg.wait_for_timeout(120)
        h,c=await ivpos();ok(h.startswith('Вопрос 5') and c==4,f'пропустили 3 — {h}, отметка на {c+1}')
        for _ in range(3): await pg.click('[data-act=ivBack]');await pg.wait_for_timeout(120)
        h,c=await ivpos();ok(h.startswith('Вопрос 2') and c==1,f'назад 3 — {h}, отметка на {c+1}')
        await pg.screenshot(path='shots/e2e_ivdots.png')
        await pg.locator('.ivdots .d').nth(7).click();await pg.wait_for_timeout(150)
        h,c=await ivpos();ok(h.startswith('Вопрос 8') and c==7,f'клик по отметке — {h}')
        ok(await pg.locator('.ivdots .d.on').count()==1,'отвеченный вопрос отмечен приглушённо')
        await pg.click('[data-act=ivPause]');await pg.wait_for_timeout(200)
        await pg.fill('#pAbout','Студент, делаю ИИ-сервисы для бизнеса, слабо разбираюсь в маркетинге');await pg.click('#pGo');await pg.wait_for_timeout(1500)
        ptxt=await pg.inner_text('#profileView');ok('пишу код на Python' in ptxt,'профиль собран на сервере')
        await pg.locator('.padd[data-k=easy] input').fill('объяснять сложное просто');await pg.press('.padd[data-k=easy] input','Enter');await pg.wait_for_timeout(800)
        ok('объяснять сложное просто' in await pg.inner_text('#profileView'),'пункт профиля добавлен вручную')
        await pg.screenshot(path='shots/e2e_profile.png',full_page=False)
        # обратная связь (#26)
        await pg.select_option('#fbKind','idea');await pg.fill('#fbText','Хочу выгрузку задач в календарь');await pg.click('#fbGo');await pg.wait_for_timeout(800)
        mails=json.loads(urllib.request.urlopen(BASE+'/__test/mails').read())
        ok('Спасибо' in await pg.inner_text('#fbMsg') and mails and mails[-1]['to']==os.environ.get('FEEDBACK_TO') and mails[-1]['reply_to']==EMAIL,'отзыв отправлен и пришёл автору')
        await pg.locator('#fbBox').screenshot(path='shots/e2e_feedback.png')
        await pg.click('[data-act=home]');await pg.wait_for_timeout(300)
        # переключатель целей: вторая цель, переключение, удаление не текущей цели
        ok('Сегодня' in await pg.inner_text('#daysPane'),'у цели с планом — расписание по дням')
        await pg.click('[data-act=compose]');await pg.wait_for_timeout(200)
        ok('Здесь появится расписание' in await pg.inner_text('#daysPane') and 'Сегодня' not in await pg.inner_text('#daysPane'),'новая цель: расписание прошлой цели скрыто')
        ok(await pg.locator('#chatIn').is_disabled() and await pg.inner_text('#gswT')=='Новая цель','новая цель: помощник выключен, в переключателе «Новая цель»')
        await pg.fill('#gGoal','Выучить 300 английских слов к экзамену по деловому английскому')
        await pg.fill('.qty[data-q=weeks] .qn','4 недели');await pg.press('.qty[data-q=weeks] .qn','Tab')
        await pg.click('#gGo');await pg.wait_for_selector('[data-act=choose]',timeout=15000);await pg.wait_for_timeout(200)
        ok('Выучить 300' in await pg.inner_text('#gswT'),'новая цель — в переключателе')
        await pg.click('#gswBtn');await pg.wait_for_timeout(200)
        n=await pg.locator('#gswPop .gpick').count();ok(n>=2,f'в списке целей: {n}')
        ok('по деловому английскому' in await pg.locator('#gswPop .gpick .gnm').first.inner_text(),'в списке — полное название цели')
        await pg.screenshot(path='shots/e2e_goals.png')
        await pg.locator('#gswPop .gpick',has_text='Найти первых 5').click();await pg.wait_for_timeout(1200)
        ok('Найти первых 5' in await pg.inner_text('#gswT') and await pg.locator('#gswPop').is_hidden(),'переключение по клику, список закрылся')
        ok(await pg.locator('#planView .tt').count()>=4,'план первой цели на месте')
        ok('Сегодня' in await pg.inner_text('#daysPane') and not await pg.locator('#chatIn').is_disabled(),'вернулись к цели — расписание и помощник снова её')
        await pg.click('#gswBtn');await pg.wait_for_timeout(150)
        await pg.locator('#gswPop .gi',has_text='Выучить 300').locator('[data-act=gdel]').click();await pg.wait_for_timeout(150)
        ok(await pg.locator('#gswPop .gdc').count()==1,'удаление спрашивает подтверждение')
        await pg.screenshot(path='shots/e2e_goal_del.png')
        await pg.locator('#gswPop [data-act=gdelYes]').click();await pg.wait_for_timeout(1500)
        ok(await pg.locator('#gswPop .gpick',has_text='Выучить 300').count()==0,'цель удалена из списка')
        ok('Найти первых 5' in await pg.inner_text('#gswT'),'текущая цель не сменилась')
        await pg.keyboard.press('Escape');await pg.wait_for_timeout(100);ok(await pg.locator('#gswPop').is_hidden(),'Esc закрывает список')
        # выход
        await pg.click('[data-act=profile]');await pg.click('#logoutBtn');await pg.wait_for_timeout(1200)
        print('STEP logout');ok(await pg.locator('#login:not([hidden])').count()==1,'после выхода — экран входа')
        await pg.goto(BASE+'/api/auth/callback?token='+'x'*30);await pg.wait_for_timeout(900)
        ok('устарела' in await pg.inner_text('#lgMsg'),'старая ссылка — понятное сообщение')
        print('ERRORS',errs);await b.close()
        return len(fails)+len(errs)
raise SystemExit(1 if asyncio.run(main()) else 0)
