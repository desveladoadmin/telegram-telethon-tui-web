import asyncio, datetime as dt, json, os, re, shlex, sqlite3, time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv
from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

console=Console(); BASE=Path(__file__).resolve().parent
EXPORT=BASE/'exports'; PIPE=BASE/'pipelines'; SESSION=BASE/'.telegram_session.txt'; STATE=BASE/'.workspace_state.json'; DB=BASE/'.cache.sqlite3'
LINK_RE=re.compile(r'https?://\\S+',re.I)
THEMES={'terminal':{'accent':'bright_cyan','ok':'green','bad':'red','panel':'cyan'},'classic':{'accent':'blue','ok':'green','bad':'red','panel':'blue'}}

@dataclass
class Job:
    id:int; kind:str; payload:dict=field(default_factory=dict); status:str='queued'; created:float=field(default_factory=time.time); started:float=0; ended:float=0; result:object=None; error:str=''

def safe_name(v): return (re.sub(r'[^A-Za-z0-9._-]+','_', (v or 'chat').strip())[:80] or 'chat')
def read_session(): return SESSION.read_text(encoding='utf-8').strip() if SESSION.exists() else ''
def write_session(s): SESSION.write_text((s or '').strip(),encoding='utf-8')
def clear_session():
    if SESSION.exists(): SESSION.unlink()

def header():
    body=Text.assemble(('Telegram Telethon TUI','bold white'),'\n',('OpenClaw-style command workspace','dim'))
    console.print(Panel(body,border_style='cyan',box=box.ROUNDED,padding=(1,2)))

def login_modes():
    t=Table(box=box.SIMPLE_HEAVY,show_header=True,header_style='bold cyan'); t.add_column('Mode'); t.add_column('Login path'); t.add_column('Best for')
    t.add_row('1','Full login: phone + OTP (+2FA)','New account connection')
    t.add_row('2','API/hash + saved local session','Fast reconnect')
    t.add_row('3','API/hash + pasted StringSession','Direct session bootstrap')
    t.add_row('4','Clear local session','Reset broken/expired session')
    console.print(t)
    return Prompt.ask('Select login mode',choices=['1','2','3','4'],default='1')

def collect_creds():
    aid=os.getenv('TG_API_ID','').strip() or Prompt.ask('Telegram API ID')
    ah=os.getenv('TG_API_HASH','').strip() or Prompt.ask('Telegram API Hash')
    ph=os.getenv('TG_PHONE','').strip()
    if not ah: raise RuntimeError('API Hash is required')
    try: return int(aid),ah,ph
    except: raise RuntimeError('API ID must be numeric')

async def authorize(client,phone_default):
    await client.connect()
    if await client.is_user_authorized(): return
    phone=Prompt.ask('Phone number (+countrycode...)',default=phone_default or '').strip()
    if not phone: raise RuntimeError('Phone number is required for OTP login.')
    sent=await client.send_code_request(phone); code=Prompt.ask('Enter OTP code')
    try: await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
    except SessionPasswordNeededError: await client.sign_in(password=Prompt.ask('2FA password',password=True))

async def login_flow():
    aid,ah,ph=collect_creds()
    while True:
        m=login_modes()
        if m=='4': clear_session(); console.print('[yellow]Saved local session cleared.[/yellow]'); continue
        if m=='1':
            c=TelegramClient(StringSession(read_session()),aid,ah); await authorize(c,ph); write_session(c.session.save()); return c
        if m=='2':
            s=os.getenv('TG_SESSION','').strip() or read_session()
            if not s: console.print('[yellow]No saved session. Use mode 1 or 3.[/yellow]'); continue
            c=TelegramClient(StringSession(s),aid,ah); await c.connect()
            if not await c.is_user_authorized(): await c.disconnect(); console.print('[yellow]Saved session invalid. Use mode 1 or 3.[/yellow]'); continue
            write_session(c.session.save()); return c
        if m=='3':
            s=Prompt.ask('Paste StringSession').strip()
            if not s: console.print('[yellow]StringSession cannot be empty.[/yellow]'); continue
            c=TelegramClient(StringSession(s),aid,ah); await c.connect()
            if not await c.is_user_authorized(): await c.disconnect(); console.print('[yellow]StringSession invalid.[/yellow]'); continue
            write_session(c.session.save()); return c

class Cache:
    def __init__(self,p):
        self.db=sqlite3.connect(str(p)); self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS chats(chat_id TEXT PRIMARY KEY,title TEXT DEFAULT "",chat_type TEXT DEFAULT "",updated_at TEXT DEFAULT "")')
        self.db.execute('CREATE TABLE IF NOT EXISTS messages(chat_id TEXT,message_id INTEGER,message_dt TEXT DEFAULT "",sender_id TEXT DEFAULT "",text TEXT DEFAULT "",has_media INTEGER DEFAULT 0,links TEXT DEFAULT "",PRIMARY KEY(chat_id,message_id))')
        self.db.execute('CREATE INDEX IF NOT EXISTS idx_msg_chat ON messages(chat_id,message_id DESC)'); self.db.commit()
    def save_chats(self,rows):
        now=dt.datetime.now().isoformat(timespec='seconds')
        for r in rows: self.db.execute('INSERT INTO chats(chat_id,title,chat_type,updated_at) VALUES(?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title,chat_type=excluded.chat_type,updated_at=excluded.updated_at',(str(r.get('chat_id') or ''),str(r.get('title') or ''),str(r.get('chat_type') or ''),now))
        self.db.commit()
    def save_msgs(self,cid,rows):
        ins=dup=0
        for r in rows:
            try:
                self.db.execute('INSERT INTO messages(chat_id,message_id,message_dt,sender_id,text,has_media,links) VALUES(?,?,?,?,?,?,?)',(str(cid),int(r.get('message_id') or 0),str(r.get('message_dt') or ''),str(r.get('sender_id') or ''),str(r.get('text') or ''),int(1 if r.get('has_media') else 0),json.dumps(r.get('links') or []))); ins+=1
            except sqlite3.IntegrityError: dup+=1
        self.db.commit(); return ins,dup
    def list_msgs(self,cid,limit,offset):
        return self.db.execute('SELECT * FROM messages WHERE chat_id=? ORDER BY message_id DESC LIMIT ? OFFSET ?',(str(cid),int(limit),int(offset))).fetchall()
    def get_msg(self,cid,mid):
        return self.db.execute('SELECT * FROM messages WHERE chat_id=? AND message_id=? LIMIT 1',(str(cid),int(mid))).fetchone()
    def range_msgs(self,cid,a,b):
        x,y=sorted((int(a),int(b))); return self.db.execute('SELECT * FROM messages WHERE chat_id=? AND message_id BETWEEN ? AND ? ORDER BY message_id ASC',(str(cid),x,y)).fetchall()
    def search(self,q,cid='',limit=80):
        qq=f"%{q.strip()}%"
        if cid: return self.db.execute('SELECT * FROM messages WHERE chat_id=? AND text LIKE ? ORDER BY message_id DESC LIMIT ?',(str(cid),qq,int(limit))).fetchall()
        return self.db.execute('SELECT * FROM messages WHERE text LIKE ? ORDER BY message_id DESC LIMIT ?',(qq,int(limit))).fetchall()

class App:
    def __init__(self,client):
        self.client=client; self.cache=Cache(DB); self.logs=deque(maxlen=100); self.jobs={}; self.q=asyncio.Queue(); self.jid=0; self.worker=None
        self.state={'theme':'terminal','selected_chat_id':'','selected_chat_title':'','preview_limit':20,'export_limit':500,'chat_offset':0,'last_query':''}; self.state.update(self._load_state())
        self.tele={'connected':True,'jobs_total':0,'jobs_done':0,'jobs_failed':0,'messages_fetched':0,'duplicates':0,'exports_done':0,'last_job_ms':0,'last_error':''}
    def _load_state(self):
        if not STATE.exists(): return {}
        try:
            x=json.loads(STATE.read_text(encoding='utf-8')); return x if isinstance(x,dict) else {}
        except: return {}
    def _save_state(self): STATE.write_text(json.dumps(self.state,indent=2,ensure_ascii=True),encoding='utf-8')
    def th(self): return THEMES.get(self.state.get('theme') or 'terminal', THEMES['terminal'])
    def log(self,l,m): self.logs.appendleft(f"[{dt.datetime.now().strftime('%H:%M:%S')}] {l.upper()}: {m}")
    async def start(self): self.worker=asyncio.create_task(self.work()); self.log('info','Workspace initialized')
    async def stop(self): await self.q.put(None); await self.worker; self._save_state()
    async def work(self):
        while True:
            job=await self.q.get()
            if job is None: self.q.task_done(); break
            job.status='running'; job.started=time.time(); self.tele['jobs_total']+=1
            try: job.result=await self.run_job(job); job.status='done'; self.tele['jobs_done']+=1
            except Exception as e: job.status='failed'; job.error=f"{type(e).__name__}: {e}"; self.tele['jobs_failed']+=1; self.tele['last_error']=job.error
            job.ended=time.time(); self.tele['last_job_ms']=int((job.ended-job.started)*1000); self.q.task_done()
    async def resolve(self,k):
        k=(k or '').strip();
        if not k: raise RuntimeError('chat id / @username required')
        return await self.client.get_entity(int(k)) if k.lstrip('-').isdigit() else await self.client.get_entity(k)
    async def run_job(self,job):
        if job.kind=='chats':
            limit=int(job.payload.get('limit') or 50); rows=[]
            async for d in self.client.iter_dialogs(limit=max(1,limit)):
                e=d.entity; typ='channel' if getattr(e,'broadcast',False) else ('group' if getattr(e,'megagroup',False) else e.__class__.__name__.replace('Peer','').lower())
                rows.append({'chat_id':str(getattr(e,'id','')),'title':d.name or '','chat_type':typ})
            self.cache.save_chats(rows); self.log('info',f"Chats fetched: {len(rows)}"); return rows
        if job.kind in ('preview','export'):
            key=str(job.payload.get('chat') or ''); limit=int(job.payload.get('limit') or 20); ent=await self.resolve(key)
            cid=str(getattr(ent,'id',key)); ttl=getattr(ent,'title',None) or getattr(ent,'username',None) or cid
            self.state.update({'selected_chat_id':cid,'selected_chat_title':ttl,'chat_offset':0}); self._save_state(); rows=[]
            async for m in self.client.iter_messages(ent,limit=max(1,limit)):
                txt=(m.message or '').replace('\\r',''); rows.append({'message_id':int(m.id or 0),'message_dt':m.date.astimezone().strftime('%Y-%m-%d %H:%M:%S') if m.date else '','sender_id':str(m.sender_id or ''),'text':txt,'has_media':bool(m.media is not None),'links':LINK_RE.findall(txt)})
            ins,dup=self.cache.save_msgs(cid,rows); self.tele['messages_fetched']+=len(rows); self.tele['duplicates']+=dup
            if job.kind=='preview': self.log('info',f"Preview fetched={len(rows)} new={ins} dup={dup}"); return rows
            EXPORT.mkdir(parents=True,exist_ok=True); out=EXPORT/f"{safe_name(ttl)}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            with out.open('w',encoding='utf-8') as f:
                for r in rows:
                    f.write(f"[{r['message_dt']}] sender={r['sender_id']} msg_id={r['message_id']}\\n");
                    if r['text']: f.write(r['text']+'\\n')
                    if r['has_media']: f.write('[media]\\n')
                    f.write('\\n')
            self.tele['exports_done']+=1; self.log('info',f"Export completed {out.name}"); return {'file':str(out),'messages':len(rows)}
        if job.kind=='search':
            q=str(job.payload.get('query') or ''); cid=str(job.payload.get('chat') or ''); limit=int(job.payload.get('limit') or 80)
            if not q.strip(): raise RuntimeError('search query required')
            self.state['last_query']=q; self._save_state(); return [dict(r) for r in self.cache.search(q,cid=cid,limit=limit)]
        if job.kind=='action':
            name=str(job.payload.get('name') or '').lower(); cid=str(job.payload.get('chat') or self.state.get('selected_chat_id') or '')
            if not cid: raise RuntimeError('select a chat first')
            if name in ('summarize','links','pipeline'):
                mid=int(job.payload.get('msg_id') or 0); r=self.cache.get_msg(cid,mid)
                if not r: raise RuntimeError(f'message {mid} not found in cache')
                if name=='summarize': txt=str(r['text'] or ''); return {'summary':txt[:300]+('...' if len(txt)>300 else ''),'message_id':mid}
                if name=='links': return {'links':json.loads(r['links'] or '[]'),'message_id':mid}
                PIPE.mkdir(parents=True,exist_ok=True); out=PIPE/'outbox.jsonl'; evt={'ts':dt.datetime.now().isoformat(timespec='seconds'),'chat_id':cid,'message_id':int(r['message_id']),'sender_id':r['sender_id'],'text':r['text'],'has_media':int(r['has_media'])}
                with out.open('a',encoding='utf-8') as f: f.write(json.dumps(evt,ensure_ascii=False)+'\\n')
                return {'pipeline_file':str(out),'message_id':int(r['message_id'])}
            if name=='export_range':
                a=int(job.payload.get('start_id') or 0); b=int(job.payload.get('end_id') or 0); rows=self.cache.range_msgs(cid,a,b)
                if not rows: raise RuntimeError('no cached messages in selected range')
                EXPORT.mkdir(parents=True,exist_ok=True); out=EXPORT/f"range_{cid}_{a}_{b}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
                with out.open('w',encoding='utf-8') as f:
                    for r in rows: f.write(f"[{r['message_dt']}] sender={r['sender_id']} msg_id={r['message_id']}\\n{r['text']}\\n\\n")
                return {'file':str(out),'messages':len(rows)}
            raise RuntimeError(f'unknown action: {name}')
        raise RuntimeError(f'unknown job kind: {job.kind}')
    async def submit(self,kind,payload=None,bg=False):
        self.jid+=1; j=Job(id=self.jid,kind=kind,payload=payload or {}); self.jobs[j.id]=j; await self.q.put(j)
        if bg: self.log('info',f"Job queued #{j.id} ({kind})"); return j
        return await self.wait(j.id)
    async def wait(self,jid):
        j=self.jobs.get(int(jid));
        if not j: raise RuntimeError(f'job {jid} not found')
        with console.status(f"Running job #{j.id} ({j.kind})...",spinner='dots'):
            while j.status in ('queued','running'): await asyncio.sleep(0.1)
        if j.status=='failed': raise RuntimeError(j.error or 'job failed')
        return j
    def dash(self):
        th=self.th(); running=len([x for x in self.jobs.values() if x.status=='running'])
        p1=Panel(f"Theme: {self.state.get('theme')}\\nSelected chat: [cyan]{self.state.get('selected_chat_id') or '-'}[/cyan]\\nTitle: [cyan]{self.state.get('selected_chat_title') or '-'}[/cyan]\\nPreview limit: {self.state.get('preview_limit')}\\nExport limit: {self.state.get('export_limit')}\\nOffset: {self.state.get('chat_offset')}\\nLast query: {self.state.get('last_query') or '-'}",title='Workspace',border_style=th['panel'],box=box.ROUNDED)
        p2=Panel(f"Connected: {'YES' if self.tele['connected'] else 'NO'}\\nQueue: {self.q.qsize()} | Running: {running}\\nJobs done/failed: {self.tele['jobs_done']}/{self.tele['jobs_failed']}\\nMessages fetched: {self.tele['messages_fetched']}\\nDuplicates skipped: {self.tele['duplicates']}\\nExports: {self.tele['exports_done']}\\nLast job ms: {self.tele['last_job_ms']}\\nLast error: {self.tele['last_error'] or '-'}",title='Health',border_style=th['panel'],box=box.ROUNDED)
        p3=Panel('\\n'.join(list(self.logs)[:8]) or 'No logs yet',title='Logs',border_style=th['panel'],box=box.ROUNDED)
        console.print(Columns([p1,p2,p3],equal=True,expand=True)); console.print(self.msg_table()); self.help()
    def msg_table(self):
        t=Table(title='Chat View',box=box.SIMPLE_HEAVY,header_style=f"bold {self.th()['accent']}"); t.add_column('Msg',style='cyan'); t.add_column('Time'); t.add_column('Sender'); t.add_column('Text',overflow='fold')
        cid=str(self.state.get('selected_chat_id') or '')
        if not cid: t.add_row('-','-','-','No chat selected. Use :open <chat> and :preview.'); return t
        rows=self.cache.list_msgs(cid,int(self.state.get('preview_limit') or 20),int(self.state.get('chat_offset') or 0))
        if not rows: t.add_row('-','-','-','No cached rows for chat. Run :preview.'); return t
        for r in rows:
            txt=(r['text'] or '').replace('\\n',' '); txt=(txt+' [media]').strip() if int(r['has_media'] or 0)==1 else txt
            t.add_row(str(r['message_id']),str(r['message_dt'] or ''),str(r['sender_id'] or ''),txt[:140])
        return t
    def help(self):
        console.print(Panel("[bold]Command palette[/bold] `:help` `:chats [limit]` `:open <chat>` `:preview [limit]` `:export [limit] [--bg]` `:search <query> [--chat <id>]` `:action summarize|links|export_range|pipeline ...` `:jobs` `:wait <id>` `:theme terminal|classic` `:switch` `:exit`",border_style=self.th()['panel'],box=box.SIMPLE))
    def hint(self,e):
        e=e.lower()
        if 'floodwait' in e: return 'Telegram rate limit hit. Wait and retry with smaller limits.'
        if 'timeout' in e: return 'Network timeout. Retry command or reduce limits.'
        if 'session' in e: return 'Switch login mode and refresh session with OTP/StringSession.'
        return 'Use :help for command examples.'
    def ok(self,m): console.print(Panel(m,title='Completed',border_style=self.th()['ok'],box=box.ROUNDED)); self.help()
    def fail(self,e): console.print(Panel(f"{e}\\n\\nHint: {self.hint(e)}",title='Action Error',border_style=self.th()['bad'],box=box.ROUNDED)); self.help()
    async def ask(self,text,default=''): return await asyncio.to_thread(Prompt.ask,text,default=default)
    async def handle(self,raw):
        cmd=(raw or '').strip();
        if cmd.startswith(':'): cmd=cmd[1:].strip()
        if not cmd: return True
        if cmd in ('1','2','3','4','5','6'): cmd={'1':'chats','2':f"preview {self.state.get('preview_limit',20)}",'3':f"export {self.state.get('export_limit',500)}",'4':'user','5':'switch','6':'exit'}[cmd]
        p=shlex.split(cmd); a=p[0].lower(); args=p[1:]
        try:
            if a in ('exit','quit','q'): return False
            if a in ('help','h','menu'): self.help(); return True
            if a=='theme':
                th=(args[0] if args else 'terminal').lower();
                if th not in THEMES: raise RuntimeError('theme must be terminal or classic')
                self.state['theme']=th; self._save_state(); self.ok(f'Theme switched to {th}'); return True
            if a=='chats':
                limit=int(args[0]) if args and args[0].lstrip('-').isdigit() else 50; bg='--bg' in args; j=await self.submit('chats',{'limit':limit},bg)
                if bg: self.ok(f'Job #{j.id} queued'); return True
                rows=j.result or []; t=Table(title='Chats',box=box.MINIMAL_DOUBLE_HEAD,header_style=f"bold {self.th()['accent']}"); t.add_column('#',style='cyan'); t.add_column('Chat ID'); t.add_column('Title'); t.add_column('Type')
                for i,r in enumerate(rows,1): t.add_row(str(i),str(r.get('chat_id') or ''),str(r.get('title') or ''),str(r.get('chat_type') or ''))
                console.print(t); self.ok(f'Loaded {len(rows)} chats'); return True
            if a=='open':
                if not args: raise RuntimeError('usage: :open <chat_id_or_username>')
                e=await self.resolve(args[0]); self.state['selected_chat_id']=str(getattr(e,'id',args[0])); self.state['selected_chat_title']=getattr(e,'title',None) or getattr(e,'username',None) or self.state['selected_chat_id']; self.state['chat_offset']=0; self._save_state(); self.ok(f"Selected chat {self.state['selected_chat_title']} ({self.state['selected_chat_id']})"); return True
            if a in ('preview','export'):
                lim=int(args[0]) if args and args[0].lstrip('-').isdigit() else int(self.state.get('preview_limit' if a=='preview' else 'export_limit') or (20 if a=='preview' else 500))
                self.state['preview_limit' if a=='preview' else 'export_limit']=lim; self._save_state(); chat=self.state.get('selected_chat_id') or await self.ask('Chat id / @username'); bg='--bg' in args; j=await self.submit(a,{'chat':chat,'limit':lim},bg)
                if bg: self.ok(f'Job #{j.id} queued for {a}'); return True
                if a=='preview': self.ok(f"Preview fetched: {len(j.result or [])} messages")
                else: self.ok(f"Export done: {(j.result or {}).get('messages',0)} messages -> {(j.result or {}).get('file','-')}")
                return True
            if a in ('search','find'):
                if not args: raise RuntimeError('usage: :search <text> [--chat <id>] [--limit <n>]')
                chat=''; limit=80; chunks=[]; i=0
                while i<len(args):
                    if args[i]=='--chat' and i+1<len(args): chat=args[i+1]; i+=2; continue
                    if args[i]=='--limit' and i+1<len(args): limit=int(args[i+1]); i+=2; continue
                    chunks.append(args[i]); i+=1
                q=' '.join(chunks).strip(); j=await self.submit('search',{'query':q,'chat':chat,'limit':limit},False); rows=j.result or []
                t=Table(title='Search Results',box=box.SIMPLE_HEAVY,header_style=f"bold {self.th()['accent']}"); t.add_column('Chat'); t.add_column('Msg',style='cyan'); t.add_column('Time'); t.add_column('Sender'); t.add_column('Text',overflow='fold')
                for r in rows[:80]:
                    txt=str(r.get('text') or '').replace('\\n',' '); txt=(txt+' [media]').strip() if int(r.get('has_media') or 0)==1 else txt
                    t.add_row(str(r.get('chat_id') or ''),str(r.get('message_id') or ''),str(r.get('message_dt') or ''),str(r.get('sender_id') or ''),txt[:120])
                console.print(t); self.ok(f'Search hits: {len(rows)}'); return True
            if a=='jobs':
                t=Table(title='Jobs',box=box.MINIMAL_DOUBLE_HEAD,header_style=f"bold {self.th()['accent']}"); t.add_column('ID',style='cyan'); t.add_column('Kind'); t.add_column('Status'); t.add_column('Duration(ms)'); t.add_column('Error',overflow='fold')
                for j in sorted(self.jobs.values(),key=lambda x:x.id,reverse=True)[:20]: dur=int((j.ended-j.started)*1000) if j.ended and j.started else 0; t.add_row(str(j.id),j.kind,j.status,str(dur),(j.error or '')[:90])
                console.print(t); self.ok('Job list shown'); return True
            if a=='wait':
                if not args: raise RuntimeError('usage: :wait <job_id>')
                j=await self.wait(int(args[0])); self.ok(f'Job #{j.id} finished with {j.status}'); return True
            if a=='user':
                me=await self.client.get_me(); console.print(Panel(f"user_id: [cyan]{getattr(me,'id','')}[/cyan]\\nusername: [cyan]{getattr(me,'username','')}[/cyan]\\nname: [cyan]{getattr(me,'first_name','')}[/cyan]\\nsession_file: [cyan]{SESSION}[/cyan]",title='Current Session',border_style=self.th()['panel'],box=box.ROUNDED)); self.ok('Session info loaded'); return True
            if a in ('j','down'): self.state['chat_offset']=int(self.state.get('chat_offset') or 0)+int(self.state.get('preview_limit') or 20); self._save_state(); self.ok(f"Offset -> {self.state['chat_offset']}"); return True
            if a in ('k','up'): self.state['chat_offset']=max(0,int(self.state.get('chat_offset') or 0)-int(self.state.get('preview_limit') or 20)); self._save_state(); self.ok(f"Offset -> {self.state['chat_offset']}"); return True
            if a=='gg': self.state['chat_offset']=0; self._save_state(); self.ok('Offset reset to top'); return True
            if a=='g': self.state['chat_offset']=1000000; self._save_state(); self.ok('Jumped near bottom'); return True
            if a=='action':
                if not args: raise RuntimeError('usage: :action summarize|links|export_range|pipeline ...')
                name=args[0].lower(); pay={'name':name,'chat':self.state.get('selected_chat_id') or ''}
                if name in ('summarize','links','pipeline'):
                    if len(args)<2: raise RuntimeError(f'usage: :action {name} <msg_id>')
                    pay['msg_id']=int(args[1])
                elif name=='export_range':
                    if len(args)<3: raise RuntimeError('usage: :action export_range <start_id> <end_id>')
                    pay['start_id']=int(args[1]); pay['end_id']=int(args[2])
                j=await self.submit('action',pay,False); r=j.result or {}
                if name=='summarize': console.print(Panel(str(r.get('summary') or ''),title='Summary',border_style=self.th()['panel'],box=box.ROUNDED))
                elif name=='links':
                    links=r.get('links') or []
                    if not links: console.print(Panel('No links found.',title='Links',border_style=self.th()['panel'],box=box.ROUNDED))
                    else:
                        t=Table(title='Links',box=box.SIMPLE); t.add_column('#',style='cyan'); t.add_column('URL')
                        for i,u in enumerate(links,1): t.add_row(str(i),str(u)); console.print(t)
                elif name=='export_range': self.ok(f"Range exported -> {r.get('file','-')}")
                elif name=='pipeline': self.ok(f"Pipeline appended -> {r.get('pipeline_file','-')}")
                if name not in ('export_range','pipeline'): self.ok(f"Action `{name}` completed")
                return True
            if a=='switch': self.ok('Use app restart for full account switch flow.'); return True
            raise RuntimeError('Unknown command. Use :help')
        except Exception as e:
            msg=f"{type(e).__name__}: {e}"; self.log('error',msg); self.fail(msg); return True

async def run():
    load_dotenv(BASE.parent/'.env',override=False); load_dotenv(BASE.parent/'.env.example',override=False); header(); client=await login_flow(); app=App(client); await app.start()
    try:
        while True:
            app.dash(); cmd=await app.ask('cmd',default=':help');
            if not await app.handle(cmd): break
    finally:
        app.tele['connected']=False; await app.stop(); await client.disconnect()

if __name__=='__main__': asyncio.run(run())
