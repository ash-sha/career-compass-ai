"""Run real Chromium against the same-origin Uvicorn demo."""
import base64,json,os,subprocess,tempfile,time,urllib.request
from pathlib import Path
import websocket
browser=os.getenv('COMPASS_CHROME_PATH','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
url=os.getenv('COMPASS_BROWSER_URL','http://127.0.0.1:8765/')
root=Path(os.getenv('COMPASS_SCREENSHOT_DIR', 'data/extraction'))
root.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as directory:
 p=subprocess.Popen([browser,'--headless=new','--no-first-run','--disable-background-networking',
 '--disable-component-update','--disable-sync','--remote-debugging-port=0',f'--user-data-dir={directory}',
 '--window-size=1500,1100','about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 try:
  portfile=Path(directory)/'DevToolsActivePort'
  for _ in range(100):
   if portfile.exists():break
   time.sleep(.1)
  port=portfile.read_text().splitlines()[0]
  targets=json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list'))
  ws=websocket.create_connection(targets[0]['webSocketDebuggerUrl'],timeout=25,suppress_origin=True)
  ident=0
  events=[]
  def send(method,**params):
   global ident
   ident+=1
   ws.send(json.dumps({'id':ident,'method':method,'params':params}))
   while True:
    x=json.loads(ws.recv())
    if x.get('id')==ident:
     if 'error'in x:raise RuntimeError(x['error'])
     return x.get('result',{})
    if 'method' in x:events.append(x)
  def js(code):
   result=send('Runtime.evaluate',expression=code,returnByValue=True)
   if 'exceptionDetails'in result:raise RuntimeError(result['exceptionDetails'])
   return result.get('result',{}).get('value')
  def wait(code,seconds=15):
   end=time.monotonic()+seconds
   while time.monotonic()<end:
    value=js(code)
    if value:return value
    time.sleep(.15)
   raise RuntimeError('Browser assertion timed out: '+code+' '+str(js("document.body.innerText.slice(-850)")))
  def click(css):
   js(f'document.querySelector({json.dumps(css)}).click()')
  def fill(css,value):
   js(f'document.querySelector({json.dumps(css)}).value={json.dumps(value)}')
  def change(css,value):
   fill(css,value)
   js(f'document.querySelector({json.dumps(css)}).dispatchEvent(new Event("change", {{bubbles:true}}))')
  def snapshot(name):
   data=send('Page.captureScreenshot',format='png',captureBeyondViewport=False)['data']
   (root/name).write_bytes(base64.b64decode(data))
  def ask(text, expected, seconds=15):
   fill('#assistantQuestion',text)
   click('#assistantForm button')
   wait(f'document.querySelector("#assistantMessages").textContent.includes({json.dumps(expected)})',seconds)
  send('Page.enable')
  send('Runtime.enable')
  send('Network.enable')
  send('Log.enable')
  send('Emulation.setDeviceMetricsOverride',width=1440,height=1050,deviceScaleFactor=1,mobile=False)
  send('Page.navigate',url=url)
  wait("document.querySelector('#postCount')?.textContent==='24'")
  wait("document.querySelector('#analytics').textContent.includes('Collection freshness')")
  snapshot('stage17-18-dashboard.png')
  click('[data-view="explore"]')
  wait("document.querySelector('#opportunityTitle').textContent.includes('24')")
  change('#organisationSelect','ssc')
  wait("document.querySelector('#opportunityTitle').textContent.endsWith('· 8')")
  change('#organisationSelect','tnpsc')
  change('#statusSelect','open')
  wait("document.querySelector('#opportunityTitle').textContent.endsWith('· 16')")
  click('#opportunityList button')
  wait("document.querySelector('#jobBody').textContent.includes('Eligibility and selection')")
  assert js("Array.from(document.querySelectorAll('#jobBody a')).some(a=>a.href.includes('tnpscexams.in'))")
  click('#closeJob')
  click('#openProfile')
  fill('#fullName','Fictional Civil Graduate')
  fill('#dateOfBirth','2001-07-01')
  fill('#location','Tamil Nadu')
  fill('#preferredGovernment','state')
  click('#addEducation')
  for key,value in {'level':'undergraduate','degree_type':'B.E.','specialisation':'Civil Engineering','status':'completed',
                    'completion_date':'2025-07-01','institution_recognised':'true'}.items():
   fill(f'#educationRows [name="{key}"]',value)
  click('#profileForm button[type="submit"]')
  wait("document.querySelector('#profileName').textContent === 'Fictional Civil Graduate'")
  send('Page.reload')
  wait("document.querySelector('#profileName')?.textContent === 'Fictional Civil Graduate'")
  wait("document.querySelector('#matchCards').textContent.includes('Potentially eligible and open · 3')")
  js("document.querySelector('#matchCards').scrollIntoView({block:'start'})")
  snapshot('stage17-18-recommendations.png')
  js("window.scrollTo(0,0)")
  wait("document.querySelector('#unreadCount').textContent==='3'")
  click('#openNotifications')
  wait("document.querySelector('#notificationList').textContent.includes('Application closes within 7 day(s)')")
  assert js("document.querySelector('#notificationList a').href.startsWith('https://www.tnpsc.gov.in/')")
  coords=js("""(()=>{ const a=document.querySelector('#notificationList a'); a.scrollIntoView({block:'center'});
    const r=a.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2}; })()""")
  send('Input.dispatchMouseEvent',type='mousePressed',button='left',clickCount=1,**coords)
  send('Input.dispatchMouseEvent',type='mouseReleased',button='left',clickCount=1,**coords)
  send('Runtime.evaluate',expression='1')
  opened_source=any(e['method']=='Page.windowOpen' and 'tnpsc.gov.in' in e['params']['url'] for e in events)
  assert opened_source, 'Official notification did not request a new tab'
  snapshot('stage17-18-notifications.png')
  js("[...document.querySelectorAll('#notificationList button')].find(b=>b.textContent==='Mark as read').click()")
  wait("document.querySelector('#unreadCount').textContent==='2'")
  click('#closeNotifications')
  # Select the reviewed match before checking the job and tracker.
  click('#matchCards .match-card button')
  wait("document.querySelector('#jobBody').textContent.includes('potentially eligible')")
  js("document.querySelector('#jobBody details:last-child').open=true")
  snapshot('stage17-18-eligibility.png')
  js("document.querySelector('#jobBody details:last-child').open=false")
  js("[...document.querySelectorAll('#jobBody button')].find(b=>b.textContent==='Save job').click()")
  wait("[...document.querySelectorAll('#jobBody button')].some(b=>b.textContent==='Saved')")
  js("[...document.querySelectorAll('#jobBody button')].find(b=>b.textContent==='Ask about this job').click()")
  ask('What is the application deadline for this post?','2027-01-06T23:59')
  change('#chatMode','universal')
  ask('How many reviewed recruitment posts exist?','24 reviewed posts')
  change('#chatMode','personalised')
  ask('Am I eligible for post 3270?','potentially eligible')
  fill('#engineSelect','agent')
  ask('Find my open profile recommendations, then check the application deadline for the top returned post. Use its post code for the deadline lookup.','application deadlines',70)
  wait("[...document.querySelectorAll('#assistantMessages .agent-trace')].at(-1)?.textContent.includes('agentic')")
  snapshot('stage17-18-agent.png')
  click('#closeAssistant')
  click('[data-view="tracker"]')
  wait("document.querySelector('#trackerList').textContent.includes('Official application status: open')")
  fill('#trackerList [name="status"]','planning')
  fill('#trackerList [name="notes"]','Fictional tracker note')
  js("[...document.querySelectorAll('#trackerList button')].find(b=>b.textContent==='Save tracking').click()")
  wait("document.querySelector('#trackerList').textContent.includes('Tracking saved')")
  snapshot('stage17-18-tracker.png')
  click('[data-view="explore"]')
  fill('#noticeSearch','nonexistent_zz111')
  click('#noticeSearchButton')
  wait("document.querySelector('#opportunityList').textContent.includes('No reviewed jobs')")
  send('Emulation.setDeviceMetricsOverride',width=390,height=844,deviceScaleFactor=1,mobile=True)
  click('.mobile-menu')
  assert js("document.querySelector('.sidebar').classList.contains('mobile-open')")
  click('[data-view="dashboard"]')
  assert js("document.documentElement.scrollWidth <= window.innerWidth")
  snapshot('stage17-18-mobile.png')
  # Exercise a deliberate transport failure after the successful journey.
  send('Network.setBlockedURLs',urls=['*/api/jobs?*'])
  click('.mobile-menu')
  click('[data-view="explore"]')
  wait("document.querySelector('#opportunityList').textContent.includes('backend is unavailable')")
  send('Network.setBlockedURLs',urls=[])
  errors=[x['params'] for x in events if x['method']=='Runtime.exceptionThrown']
  bad=[x['params']['response']['url'] for x in events if x['method']=='Network.responseReceived'
       and x['params']['response']['status']>=400 and '/api/' in x['params']['response']['url']]
  log_errors=[{'text':x['params']['entry']['text'],'url':x['params']['entry'].get('url')} for x in events if x['method']=='Log.entryAdded'
              and x['params']['entry'].get('level')=='error']
  print(json.dumps({'actual_chrome':True,'runtime_errors':len(errors),'failed_api_requests':bad,
    'browser_error_messages':log_errors,'viewport_mobile':390,'simulated_backend_failure_displayed':True,'profile_persisted':True,'notifications_marked_read':True,'official_source_open_requested':opened_source,
    'agent_trace':js("[...document.querySelectorAll('#assistantMessages .agent-trace')].at(-1)?.textContent")},indent=2))
  assert not errors and not bad
 finally:
  p.terminate()
  p.wait(timeout=10)
