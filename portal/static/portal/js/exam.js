(function () {
  const workspace = document.querySelector('.exam-workspace');
  if (!workspace) return;
  const attemptId = workspace.dataset.attempt;
  const saveUrl = workspace.dataset.saveUrl;
  const submitUrl = workspace.dataset.submitUrl;
  const csrf = document.querySelector('input[name=csrfmiddlewaretoken]')?.value || document.querySelector('meta[name=csrf-token]')?.content;
  const panels = [...document.querySelectorAll('.question-panel')];
  const palette = [...document.querySelectorAll('.palette-item')];
  const state = document.getElementById('saveState');
  const timerText = document.getElementById('timerText');
  const timerBox = document.getElementById('examTimer');
  let current = 0;
  let seconds = Number(timerBox?.dataset.seconds || 0);
  let elapsedOnQuestion = 0;
  let syncTimer = null;
  let attemptClosed = false;
  let clock = null;
  let autosaveInterval = null;
  const setStatus = (text, cls='') => { if (state) { state.textContent = text; state.className = 'save-state ' + cls; } };
  const parseAnswer = panel => {
    const id = panel.dataset.questionId;
    const type = panel.dataset.type;
    if (type === 'MULTI_MCQ') return {values: [...panel.querySelectorAll('input[type=checkbox]:checked')].map(x=>x.value)};
    if (['SINGLE_MCQ','ASSERTION_REASON','TRUE_FALSE'].includes(type)) return {value: panel.querySelector('input[type=radio]:checked')?.value || ''};
    if (type === 'MATCH_COLUMNS') {
      const matches = {}; panel.querySelectorAll('[data-match-key]').forEach(el=>{matches[el.dataset.matchKey]=el.value;});
      return {matches};
    }
    if (type === 'FILL_BLANK') return {values:[...panel.querySelectorAll('[data-blank-index]')].sort((a,b)=>Number(a.dataset.blankIndex)-Number(b.dataset.blankIndex)).map(x=>x.value)};
    if (type === 'STEPWISE') return {steps:[...panel.querySelectorAll('[data-step-index]')].sort((a,b)=>Number(a.dataset.stepIndex)-Number(b.dataset.stepIndex)).map((x,i)=>({step:i,value:x.value}))};
    const input = panel.querySelector('.student-answer');
    return {value: input ? input.value : ''};
  };
  const hasAnswer = a => {
    if (!a) return false;
    if (Array.isArray(a.values)) return a.values.some(value=>String(value||'').trim().length>0);
    if (a.matches && typeof a.matches==='object') return Object.values(a.matches).some(value=>String(value||'').trim().length>0);
    if (Array.isArray(a.steps)) return a.steps.some(step=>String(step.value||'').trim().length>0);
    return Boolean(String(a.value || '').trim());
  };
  const refreshPalette = (panel, saved=false) => {
    const index = Number(panel.dataset.questionIndex);
    const btn = palette[index];
    if (!btn) return;
    const answer = parseAnswer(panel);
    btn.classList.remove('answered','unanswered','not-visited');
    btn.classList.add(hasAnswer(answer) ? 'answered' : 'unanswered');
    if (panel.dataset.marked === 'true') btn.classList.add('review'); else btn.classList.remove('review');
  };
  const stopAfterSubmission = () => {
    if (attemptClosed) return;
    attemptClosed = true;
    if (clock) clearInterval(clock);
    if (autosaveInterval) clearInterval(autosaveInterval);
    clearTimeout(syncTimer);
    panels.forEach(panel => localStorage.removeItem(`vision-attempt-${attemptId}-${panel.dataset.questionId}`));
    setStatus('● Examination already submitted. Opening the result page…','success');
    setTimeout(() => window.location.reload(), 250);
  };
  const collectAndSave = async (panel, keepalive=false) => {
    if (attemptClosed) return false;
    const payload = {question_id:Number(panel.dataset.questionId), answer:parseAnswer(panel), is_review:panel.dataset.marked==='true', time_spent_seconds:elapsedOnQuestion};
    localStorage.setItem(`vision-attempt-${attemptId}-${payload.question_id}`, JSON.stringify(payload));
    setStatus('● Saving…','saving');
    if (!navigator.onLine) { setStatus('● Offline · queued locally','warning'); return false; }
    try {
      const response = await fetch(saveUrl, {method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':csrf}, body:JSON.stringify(payload), credentials:'same-origin', keepalive});
      const data = await response.json();
      if (!response.ok) {
        if (data.submitted || response.status === 409) stopAfterSubmission();
        else setStatus(data.message || '● Save failed','error');
        return false;
      }
      localStorage.removeItem(`vision-attempt-${attemptId}-${payload.question_id}`);
      setStatus('● Saved','success'); refreshPalette(panel,true); return true;
    } catch (_) { setStatus('● Save failed · queued locally','error'); return false; }
  };
  const restoreLocal = () => {
    panels.forEach(panel => {
      const key = `vision-attempt-${attemptId}-${panel.dataset.questionId}`;
      const raw = localStorage.getItem(key);
      if (!raw) return;
      try {
        const payload = JSON.parse(raw); const ans = payload.answer || {};
        if (Array.isArray(ans.values) && panel.dataset.type==='MULTI_MCQ') panel.querySelectorAll('input[type=checkbox]').forEach(el => el.checked=ans.values.includes(el.value));
        else if (Array.isArray(ans.values) && panel.dataset.type==='FILL_BLANK') panel.querySelectorAll('[data-blank-index]').forEach(el=>{el.value=ans.values[Number(el.dataset.blankIndex)]||'';});
        else if (ans.matches) panel.querySelectorAll('[data-match-key]').forEach(el=>{el.value=ans.matches[el.dataset.matchKey]||'';});
        else if (Array.isArray(ans.steps)) panel.querySelectorAll('[data-step-index]').forEach(el=>{el.value=ans.steps[Number(el.dataset.stepIndex)]?.value||'';});
        else if (ans.value !== undefined) {
          const radio = panel.querySelector(`input[type=radio][value="${CSS.escape(String(ans.value))}"]`);
          if (radio) radio.checked=true; else { const input=panel.querySelector('.student-answer'); if(input) input.value=ans.value; }
        }
        if (payload.is_review) panel.dataset.marked='true';
        refreshPalette(panel);
      } catch (_) {}
    });
  };
  const show = index => {
    if (index < 0 || index >= panels.length) return;
    panels[current].hidden = true; panels[index].hidden = false; current = index; elapsedOnQuestion = 0;
    palette.forEach((b,i)=>b.classList.toggle('current',i===index));
    const panel = panels[current]; collectAndSave(panel); 
    const prev=panel.querySelector('.prev-question'); const next=panel.querySelector('.next-question');
    if(prev) prev.disabled=current===0; if(next) next.textContent=current===panels.length-1?'Finish review':'Next →';
    refreshSummary();
  };
  const refreshSummary = () => {
    let unanswered=0, answered=0;
    panels.forEach(p=>{if(hasAnswer(parseAnswer(p))) answered++; else unanswered++;});
    const el=document.getElementById('submitSummary'); if(el) el.textContent=`${answered} answered · ${unanswered} unanswered. You may submit with blank answers.`;
  };
  panels.forEach((panel,index)=>{
    panel.querySelectorAll('input,textarea,select').forEach(el=>el.addEventListener('change',()=>{collectAndSave(panel);refreshPalette(panel);refreshSummary();}));
    panel.querySelectorAll('textarea,input.student-answer').forEach(el=>el.addEventListener('input',()=>{refreshPalette(panel);refreshSummary();clearTimeout(syncTimer);syncTimer=setTimeout(()=>collectAndSave(panel),500);}));
    panel.querySelector('.review-toggle')?.addEventListener('click',()=>{panel.dataset.marked=panel.dataset.marked==='true'?'false':'true';panel.querySelector('.review-toggle').textContent=panel.dataset.marked==='true'?'★ Marked for review':'☆ Mark for review';refreshPalette(panel);collectAndSave(panel);});
    panel.querySelector('.prev-question')?.addEventListener('click',()=>{collectAndSave(panel).finally(()=>show(current-1));});
    panel.querySelector('.next-question')?.addEventListener('click',()=>{collectAndSave(panel).finally(()=>show(current+1));});
  });
  palette.forEach((btn,i)=>btn.addEventListener('click',()=>collectAndSave(panels[current]).finally(()=>show(i))));
  const submit = async () => {
    if (!confirm('Submit your examination now? You cannot change answers after submission.')) return;
    const saved = await collectAndSave(panels[current], true);
    if (saved) document.getElementById('autoSubmitForm').submit();
    else setStatus('● Your latest answer is not confirmed on the server. Reconnect and submit again.','error');
  };
  document.getElementById('submitExam')?.addEventListener('click',submit);
  const tick = () => {
    if (attemptClosed) return;
    seconds = Math.max(0,seconds-1);
    const m=String(Math.floor(seconds/60)).padStart(2,'0'), s=String(seconds%60).padStart(2,'0');
    if(timerText) timerText.textContent=`${m}:${s}`;
    if(timerBox) timerBox.classList.toggle('urgent',seconds<=300);
    if(seconds===300 || seconds===60) { try { if(Notification.permission==='granted') new Notification('Examination time warning',{body:`${seconds/60} minute(s) remaining.`}); } catch (_) {} }
    if(seconds<=0){
      clearInterval(clock);
      collectAndSave(panels[current],true).then(saved=>{
        if(saved) document.getElementById('autoSubmitForm').submit();
        else setStatus('● Time limit reached. Reconnect to finalise your saved attempt.','error');
      });
    }
  };
  clock=setInterval(tick,1000);
  autosaveInterval=setInterval(()=>{if (!attemptClosed) { elapsedOnQuestion+=15; collectAndSave(panels[current]); }},15000);
  window.addEventListener('online',()=>{if (attemptClosed) return; setStatus('● Reconnecting…','saving');panels.forEach(p=>{const key=`vision-attempt-${attemptId}-${p.dataset.questionId}`;if(localStorage.getItem(key)){try{const data=JSON.parse(localStorage.getItem(key));fetch(saveUrl,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(data),credentials:'same-origin'}).then(r=>{if(r.ok)localStorage.removeItem(key);});}catch(_){}}});});
  window.addEventListener('beforeunload',()=>{if (attemptClosed) return; const panel=panels[current];if(panel){const payload={question_id:Number(panel.dataset.questionId),answer:parseAnswer(panel),is_review:panel.dataset.marked==='true',time_spent_seconds:elapsedOnQuestion};localStorage.setItem(`vision-attempt-${attemptId}-${payload.question_id}`,JSON.stringify(payload));}});
  restoreLocal(); panels.forEach(refreshPalette); show(0); tick();
})();
