(() => {
  const form = document.getElementById('questionEditorForm') || document.getElementById('examQuestionEditorForm');
  if (!form) return;

  const categoryEl = document.getElementById('questionCategoryCards');
  const typeCardsEl = document.getElementById('questionTypeCards');
  const editor = document.getElementById('typeSpecificEditor');
  const typeSelect = form.querySelector('[name="question_type"]');
  const optionsField = form.querySelector('[name="options_json"]');
  const correctField = form.querySelector('[name="correct_answer_json"]');
  const dataField = form.querySelector('[name="question_data_json"]');
  const passageField = document.getElementById('passageField');
  const imageField = document.getElementById('imageField');
  const caseGroupField = document.getElementById('caseGroupField');
  const promptLabel = document.getElementById('questionPromptLabel');
  const promptHelp = document.getElementById('questionPromptHelp');
  const previewContent = document.getElementById('questionPreviewContent');
  const negativeMarksField = document.getElementById('negativeMarksField');
  const multiScoringFields = document.getElementById('multiScoringFields');
  const evaluationModeField = document.getElementById('evaluationModeField');
  const manualEvaluationNote = document.getElementById('manualEvaluationNote');
  const numericalToleranceField = document.getElementById('numericalToleranceField');
  if (!typeSelect || !optionsField || !correctField || !dataField || !editor) return;

  const catalog = {
    objective: [
      ['SINGLE_MCQ','Single-correct MCQ','Select one correct option.'],
      ['MULTI_MCQ','Multiple-correct MCQ','Select every correct option.'],
      ['ASSERTION_REASON','Assertion and Reason','Two statements with four standard CBSE choices.'],
      ['TRUE_FALSE','True / False','Choose whether the statement is true or false.'],
      ['MATCH_COLUMNS','Match the Columns','Match each item in Column A with Column B.'],
      ['FILL_BLANK','Fill in the Blanks','Add answer boxes for each marked blank.']
    ],
    written: [
      ['ONE_WORD','One-word Answer','A single word, value or term.'],
      ['VERY_SHORT','Very Short Answer','A brief response, usually a phrase or a few lines.'],
      ['SHORT','Short Answer','A concise structured response.'],
      ['LONG','Long Answer','A detailed explanation with appropriate steps.']
    ],
    competency: [
      ['CASE_BASED','Case-based Question','A case passage followed by a question.'],
      ['SOURCE_BASED','Source-based Question','A supplied source followed by a question.'],
      ['DATA_INTERPRETATION','Data Interpretation','Read a table of data and answer a question.'],
      ['DIAGRAM_BASED','Diagram-based Question','Use an uploaded diagram or image.']
    ],
    mathematical: [
      ['NUMERICAL','Numerical Answer','Enter a number with an accepted tolerance.'],
      ['MATH_EXPRESSION','Mathematical Expression','Enter a formula or mathematical expression.'],
      ['STEPWISE','Stepwise Solution','Break the solution into marked steps.'],
      ['CUSTOM','Custom / Manual','A flexible response that needs manual evaluation.']
    ]
  };
  const stimulusTypes = ['CASE_BASED','SOURCE_BASED','DATA_INTERPRETATION','DIAGRAM_BASED'];
  const defaultOptions = () => [
    {key:'A', text:''}, {key:'B', text:''}, {key:'C', text:''}, {key:'D', text:''}
  ];
  const defaultSteps = () => {
    const maximum = Number(document.getElementById('id_marks')?.value || 1);
    const allocation = Number.isFinite(maximum) && maximum > 0 ? Math.round(maximum * 50) / 100 : 0.5;
    return [{label:'Step 1',marks:allocation},{label:'Step 2',marks:allocation}];
  };
  const assertionOptions = [
    {key:'A',text:'Both Assertion and Reason are true, and Reason is the correct explanation of Assertion.'},
    {key:'B',text:'Both Assertion and Reason are true, but Reason is not the correct explanation of Assertion.'},
    {key:'C',text:'Assertion is true, but Reason is false.'},
    {key:'D',text:'Assertion is false, but Reason is true.'}
  ];
  const parse = (raw, fallback) => { try { return raw ? JSON.parse(raw) : fallback; } catch (_) { return fallback; } };
  const activeType = typeSelect.value || 'SINGLE_MCQ';
  let options = parse(optionsField.value, []);
  let correct = parse(correctField.value, {});
  let data = parse(dataField.value, {});

  // Normalize legacy Question Bank records into the visual editor's schema.
  // Older versions allowed option strings and scalar/list answer keys.
  const optionKey = index => index < 26 ? String.fromCharCode(65 + index) : `O${index + 1}`;
  if (Array.isArray(options)) {
    options = options.map((option, index) => {
      if (typeof option === 'string' || typeof option === 'number') return {key: optionKey(index), text: String(option)};
      if (option && typeof option === 'object') return {
        key: String(option.key || optionKey(index)),
        text: String(option.text ?? option.label ?? '')
      };
      return {key: optionKey(index), text: ''};
    });
  } else if (options && typeof options === 'object') {
    options = Object.entries(options).map(([key, value], index) => ({
      key: String(key || optionKey(index)),
      text: String(value ?? '')
    }));
  } else options = [];

  if (Array.isArray(correct)) {
    correct = activeType === 'MULTI_MCQ' ? {values:correct.map(String)} : {value:String(correct[0] ?? '')};
  } else if (typeof correct === 'string' || typeof correct === 'number') {
    correct = {value:String(correct)};
  }
  if (!correct || Array.isArray(correct) || typeof correct !== 'object') correct = {};
  if (!data || Array.isArray(data) || typeof data !== 'object') data = {};
  if (activeType === 'FILL_BLANK' || (stimulusTypes.includes(activeType) && data.response_type === 'FILL_BLANK')) {
    if (!Array.isArray(correct.blanks)) {
      const legacyBlanks = Array.isArray(correct.values) ? correct.values : (correct.value !== undefined ? [correct.value] : []);
      correct = {...correct, blanks:legacyBlanks.map(value => String(value ?? ''))};
    }
    if (!data.blank_count) data.blank_count = Math.max(1, correct.blanks.length || 1);
  }
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const getType = () => typeSelect.value || 'SINGLE_MCQ';
  const getCategory = type => Object.keys(catalog).find(key => catalog[key].some(item => item[0] === type)) || 'objective';
  const input = (label, key, value='', placeholder='') => `<label class="builder-field"><span>${label}</span><input type="${key==='blank_count'?'number':'text'}" ${key==='blank_count'?'min="1" max="10" step="1"':''} data-k="${key}" value="${esc(value)}" placeholder="${esc(placeholder)}"></label>`;
  const textarea = (label, key, value='', placeholder='') => `<label class="builder-field"><span>${label}</span><textarea rows="3" data-k="${key}" placeholder="${esc(placeholder)}">${esc(value)}</textarea></label>`;
  const select = (label, key, items, value) => `<label class="builder-field"><span>${label}</span><select data-k="${key}">${items.map(([v,l])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(l)}</option>`).join('')}</select></label>`;
  const optionRows = (allowMany=false) => {
    if (!options.length) options = defaultOptions();
    return `<div class="builder-subheading"><div><b>Answer options</b><small>Write each option separately. Labels are assigned automatically.</small></div><button class="btn btn-glass btn-small" type="button" data-action="add-option" ${options.length>=8?'disabled':''}>＋ Add option</button></div>
      <div class="builder-option-list">${options.map((opt,i)=>`<div class="builder-option-row" data-option-index="${i}">
        <span class="builder-option-key">${esc(opt.key || String.fromCharCode(65+i))}</span>
        <input type="text" data-option-text="${i}" value="${esc(opt.text)}" placeholder="Enter option ${i+1}">
        <label class="builder-correct-choice"><input type="${allowMany?'checkbox':'radio'}" name="builder-correct-option" data-correct-option="${i}" value="${esc(opt.key)}" ${allowMany ? ((correct.values||[]).includes(opt.key)?'checked':'') : (correct.value===opt.key?'checked':'')}> <span>Correct</span></label>
        ${options.length>2?`<button type="button" class="builder-remove" data-action="remove-option" data-index="${i}" aria-label="Remove option">×</button>`:''}
      </div>`).join('')}</div>`;
  };
  const captureOptions = multi => {
    const fields = [...editor.querySelectorAll('[data-option-text]')];
    options = fields.map((el,i)=>({key:String.fromCharCode(65+i),text:el.value.trim()}));
    const selected = [...editor.querySelectorAll('[data-correct-option]:checked')].map(el=>options[Number(el.dataset.correctOption)]?.key).filter(Boolean);
    correct = multi ? {values:selected} : {value:selected[0] || ''};
  };
  const render = () => {
    const type = getType();
    const stimulus = stimulusTypes.includes(type);
    if (passageField) passageField.hidden = !stimulus;
    if (imageField) imageField.hidden = type !== 'DIAGRAM_BASED';
    if (caseGroupField) caseGroupField.hidden = !stimulus;
    const responseType = stimulus ? (data.response_type || (type==='DIAGRAM_BASED'?'SHORT':'SINGLE_MCQ')) : type;
    const manualOnly = ['VERY_SHORT','SHORT','LONG','CUSTOM','STEPWISE','MATH_EXPRESSION'].includes(responseType);
    if (negativeMarksField) negativeMarksField.hidden = !['SINGLE_MCQ','ASSERTION_REASON','TRUE_FALSE','ONE_WORD'].includes(responseType);
    if (multiScoringFields) multiScoringFields.hidden = responseType !== 'MULTI_MCQ';
    if (numericalToleranceField) numericalToleranceField.hidden = responseType !== 'NUMERICAL';
    if (evaluationModeField) evaluationModeField.hidden = manualOnly;
    if (manualEvaluationNote) manualEvaluationNote.hidden = !manualOnly;
    if (promptLabel && promptHelp) {
      if (type==='ASSERTION_REASON') { promptLabel.textContent='Instruction for the Assertion–Reason item'; promptHelp.textContent='A common instruction is: “Select the correct option.” The Assertion and Reason are entered separately below.'; }
      else if (type==='MATCH_COLUMNS') { promptLabel.textContent='Matching instruction'; promptHelp.textContent='For example: “Match the items in Column A with the correct items in Column B.”'; }
      else if (type==='FILL_BLANK') { promptLabel.textContent='Sentence containing the blanks'; promptHelp.textContent='Use “Insert blank at cursor” in the answer builder to place each blank in the sentence, or use the numbered answer fields below it.'; }
      else { promptLabel.textContent='Question / prompt'; promptHelp.textContent=stimulus ? 'Write the actual sub-question students must answer using the supporting material.' : 'Write the exact instruction students will read.'; }
    }
    data.schema_version = 2;
    let html = '';

    if (type === 'SINGLE_MCQ' || type === 'MULTI_MCQ') {
      html = optionRows(type === 'MULTI_MCQ');
    } else if (type === 'ASSERTION_REASON') {
      options = assertionOptions;
      html = `<div class="builder-two-col">${textarea('Assertion (A)','assertion',data.assertion||'','Enter the assertion statement')}${textarea('Reason (R)','reason',data.reason||'','Enter the reason statement')}</div><div class="builder-subheading"><div><b>Standard answer choices</b><small>Select the correct statement combination.</small></div></div><div class="builder-assertion-choices">${assertionOptions.map(option=>`<label class="builder-assertion-choice"><input type="radio" name="assertion-correct" value="${option.key}" ${correct.value===option.key?'checked':''}><span class="option-key">${option.key}</span><span>${esc(option.text)}</span></label>`).join('')}</div><p class="builder-help">These are the standard four Assertion–Reason answer combinations. Their wording is fixed to keep the format consistent.</p>`;
    } else if (type === 'TRUE_FALSE') {
      html = `<div class="builder-subheading"><div><b>Correct answer</b><small>Students will see the standard True / False choices.</small></div></div><div class="builder-answer-chips"><label><input type="radio" name="tf-correct" value="True" ${correct.value==='True'?'checked':''}> True</label><label><input type="radio" name="tf-correct" value="False" ${correct.value==='False'?'checked':''}> False</label></div>`;
      options = [{key:'True',text:'True'},{key:'False',text:'False'}];
    } else if (type === 'MATCH_COLUMNS') {
      const left = data.column_a || [{key:'A',text:''},{key:'B',text:''},{key:'C',text:''}];
      const right = data.column_b || [{key:'1',text:''},{key:'2',text:''},{key:'3',text:''}];
      const pairs = correct.pairs || {};
      html = `<div class="builder-match-grid"><div><div class="builder-subheading"><b>Column A</b><button type="button" class="btn btn-glass btn-small" data-action="add-left" ${left.length>=10?'disabled':''}>＋ Add row</button></div>${left.map((x,i)=>`<label class="builder-match-row"><b>${esc(x.key||String.fromCharCode(65+i))}</b><input data-left="${i}" value="${esc(x.text)}" placeholder="Item ${i+1}"></label>`).join('')}</div><div><div class="builder-subheading"><b>Column B</b><button type="button" class="btn btn-glass btn-small" data-action="add-right" ${right.length>=10?'disabled':''}>＋ Add row</button></div>${right.map((x,i)=>`<label class="builder-match-row"><b>${esc(x.key||String(i+1))}</b><input data-right="${i}" value="${esc(x.text)}" placeholder="Item ${i+1}"></label>`).join('')}</div></div><div class="builder-subheading"><div><b>Correct matching</b><small>Choose the correct Column B item for each Column A item.</small></div></div><div class="builder-pair-grid">${left.map((x,i)=>`<label class="builder-match-row"><b>${esc(x.key||String.fromCharCode(65+i))}</b><select data-pair="${i}"><option value="">Select match</option>${right.map((y,j)=>`<option value="${esc(y.key||String(j+1))}" ${(pairs[x.key||String.fromCharCode(65+i)]===(y.key||String(j+1)))?'selected':''}>${esc(y.key||String(j+1))} · ${esc(y.text)}</option>`).join('')}</select></label>`).join('')}</div>`;
    } else if (type === 'FILL_BLANK') {
      const count = Math.max(1, Number(data.blank_count || (correct.blanks||[]).length || 1));
      const blanks = Array.isArray(correct.blanks) ? correct.blanks : (correct.value !== undefined ? [correct.value] : []);
      html = `${input('Number of blanks','blank_count',count,'1')}<p class="builder-help">Place your cursor in the question prompt and use this button to insert an underlined blank. You can also keep the prompt as-is and students will receive numbered answer fields below it. Maximum 10 answers.</p><button class="btn btn-glass btn-small" type="button" data-action="insert-blank">＋ Insert blank at cursor</button><div class="builder-blank-list">${Array.from({length:Math.min(10,count)},(_,i)=>input(`Correct answer for blank ${i+1}`,`blank-answer-${i}`,blanks[i]||'','Expected answer')).join('')}</div>`;
    } else if (stimulus) {
      const response = data.response_type || (type==='DIAGRAM_BASED'?'SHORT':'SINGLE_MCQ');
      const responseOptions = [['SINGLE_MCQ','Single-correct MCQ'],['MULTI_MCQ','Multiple-correct MCQ'],['TRUE_FALSE','True / False'],['FILL_BLANK','Fill in the Blanks'],['ONE_WORD','One-word Answer'],['VERY_SHORT','Very Short Answer'],['SHORT','Short Answer'],['LONG','Long Answer'],['NUMERICAL','Numerical Answer'],['MATH_EXPRESSION','Mathematical Expression'],['STEPWISE','Stepwise Solution'],['CUSTOM','Custom / Manual']];
      html = `${select('Student response format','response_type',responseOptions,response)}<p class="builder-help">The passage, source or diagram is shared context. Each related sub-question can use the same Linked case / source group name.</p>`;
      if (type === 'DATA_INTERPRETATION') {
        const table = data.table || {headers:['Column 1','Column 2'],rows:[['','']]};
        const lines = (table.rows||[]).map(row=>row.join(' | ')).join('\n');
        html += `${input('Table headings (separate with |)','table_headers',(table.headers||[]).join(' | '),'Year | Value')}${textarea('Table rows (one row per line, values separated by |)','table_rows',lines,'2024 | 120\n2025 | 135')}`;
      }
      if (response==='SINGLE_MCQ' || response==='MULTI_MCQ') html += optionRows(response==='MULTI_MCQ');
      if (response==='TRUE_FALSE') html += `<div class="builder-answer-chips"><label><input type="radio" name="tf-correct" value="True" ${correct.value==='True'?'checked':''}> True</label><label><input type="radio" name="tf-correct" value="False" ${correct.value==='False'?'checked':''}> False</label></div>`;
      if (response==='NUMERICAL') html += `${input('Expected numerical answer','stimulus_numeric',correct.value||'','e.g. 9.8')}${input('Unit (optional)','stimulus_unit',data.unit||'','e.g. m/s²')}`;
      if (response==='MATH_EXPRESSION') html += `${textarea('Expected expression','stimulus_math_expression',correct.expression||correct.value||'','Enter the expected expression')}${textarea('Marking guidance','stimulus_rubric',data.rubric||'','Describe accepted equivalent forms and reasoning')}`;
      if (response==='STEPWISE') {
        const steps=data.steps||[{label:'Step 1',marks:1},{label:'Step 2',marks:1}];
        html += `<div class="builder-subheading"><div><b>Solution steps</b><small>Students will enter working for each step. Manual marking is used.</small></div><button class="btn btn-glass btn-small" type="button" data-action="add-step" ${steps.length>=12?'disabled':''}>＋ Add step</button></div><div class="builder-step-list">${steps.map((step,i)=>`<div class="builder-step-row"><span>${i+1}</span><input data-step-label="${i}" value="${esc(step.label)}" placeholder="Step description"><input type="number" min="0" step="0.5" data-step-marks="${i}" value="${esc(step.marks)}" aria-label="Marks"><button type="button" class="builder-remove" data-action="remove-step" data-index="${i}" ${steps.length<=2?'disabled':''}>×</button></div>`).join('')}</div>${textarea('Examiner rubric (optional)','stimulus_rubric',data.rubric||'','Key steps and expected reasoning')}`;
      }
      if (response==='CUSTOM') html += `${textarea('Suggested answer / marking guidance','sample_answer',data.sample_answer||'','Reference answer for the examiner')}${textarea('Marking rubric','stimulus_rubric',data.rubric||'','Key points students should include')}`;
      if (response==='FILL_BLANK') html += `${input('Number of blanks','blank_count',data.blank_count||1,'1')}<p class="builder-help">Place your cursor in the question prompt and use this button to insert an underlined blank. Students will also receive numbered answer fields below the prompt.</p><button class="btn btn-glass btn-small" type="button" data-action="insert-blank">＋ Insert blank at cursor</button><div class="builder-blank-list">${Array.from({length:Math.max(1,Math.min(10,Number(data.blank_count||1)))},(_,i)=>input(`Correct answer for blank ${i+1}`,`blank-answer-${i}`,(correct.blanks||((correct.value!==undefined)?[correct.value]:[]))[i]||'','Expected answer')).join('')}</div>`;
      if (['ONE_WORD','VERY_SHORT','SHORT','LONG'].includes(response)) html += textarea('Suggested answer / marking guidance','sample_answer',data.sample_answer||'','Enter a reference answer for the examiner');
    } else if (type === 'NUMERICAL') {
      html = `${input('Expected numerical answer','numeric_answer',correct.value||'','e.g. 9.8')}${input('Unit (optional)','unit',data.unit||'','e.g. m/s²')}<p class="builder-help">Set the accepted numerical tolerance in Marks and evaluation.</p>`;
    } else if (type === 'MATH_EXPRESSION') {
      html = `${textarea('Expected expression','math_expression',correct.expression||correct.value||'','e.g. 2x + 3 = 7')}${textarea('Marking guidance','rubric',data.rubric||'','Describe acceptable equivalent steps or forms.')}`;
    } else if (type === 'STEPWISE') {
      const steps = data.steps || defaultSteps();
      html = `<div class="builder-subheading"><div><b>Solution steps</b><small>Marks are guidelines; the examiner awards marks manually.</small></div><button class="btn btn-glass btn-small" type="button" data-action="add-step" ${steps.length>=12?'disabled':''}>＋ Add step</button></div><div class="builder-step-list">${steps.map((step,i)=>`<div class="builder-step-row"><span>${i+1}</span><input data-step-label="${i}" value="${esc(step.label)}" placeholder="Step description"><input type="number" min="0" step="0.5" data-step-marks="${i}" value="${esc(step.marks)}" aria-label="Marks"><button type="button" class="builder-remove" data-action="remove-step" data-index="${i}" ${steps.length<=2?'disabled':''}>×</button></div>`).join('')}</div>${textarea('Examiner rubric (optional)','rubric',data.rubric||'','Key steps, method marks and expected reasoning')}`;
    } else if (type === 'ONE_WORD') {
      html = input('Expected one-word answer','short_answer',correct.value||'','Expected word or term');
    } else if (['VERY_SHORT','SHORT','LONG','CUSTOM'].includes(type)) {
      html = `${textarea('Suggested answer / marking guidance','sample_answer',data.sample_answer||'','Reference answer for the examiner')}${textarea('Marking rubric','rubric',data.rubric||'','Key points students should include')}`;
    }
    editor.innerHTML = html;
    markCards(type);
    syncFields();
  };
  const renderPreview = () => {
    if (!previewContent) return;
    const type = getType();
    const stimulus = stimulusTypes.includes(type);
    const response = stimulus ? (data.response_type || 'SHORT') : type;
    const prompt = document.getElementById('id_text')?.value.trim() || 'Your question prompt will appear here.';
    const passage = document.getElementById('id_passage')?.value.trim() || '';
    const nl = value => esc(value).replace(/\r?\n/g, '<br>');
    const optionsHtml = (options || []).filter(x => x && String(x.text || '').trim()).map((x,i) => `<div class="preview-option"><span>${response==='MULTI_MCQ'?'□':'○'}</span><b>${esc(x.key || String.fromCharCode(65+i))}</b><span>${nl(x.text)}</span></div>`).join('');
    let html = '<div class="preview-question-shell">';
    if (stimulus && passage) html += `<div class="preview-context"><b>${type==='CASE_BASED'?'Case study':type==='SOURCE_BASED'?'Source material':'Supporting material'}</b><p>${nl(passage)}</p></div>`;
    if (type==='ASSERTION_REASON') html += `<div class="assertion-reason-block"><p><b>Assertion (A):</b> ${nl(data.assertion || 'Your assertion will appear here.')}</p><p><b>Reason (R):</b> ${nl(data.reason || 'Your reason will appear here.')}</p></div>`;
    if (type==='DATA_INTERPRETATION') {
      const table = data.table || {};
      if (table.headers?.length) html += `<div class="table-card question-data-table"><table><thead><tr>${table.headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${(table.rows||[]).map(row=>`<tr>${row.map(cell=>`<td>${esc(cell)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
    }
    if (type==='DIAGRAM_BASED') {
      const file = document.getElementById('id_image')?.files?.[0];
      html += `<div class="preview-diagram-note">${file ? `Selected diagram: ${esc(file.name)}` : 'The uploaded diagram will appear above the question for students.'}</div>`;
    }
    let previewPrompt = nl(prompt);
    if (response==='FILL_BLANK') previewPrompt = previewPrompt.replaceAll('[[blank]]', '<span class="question-blank-slot">____________</span>');
    if (type!=='ASSERTION_REASON' || prompt) html += `<div class="preview-prompt">${previewPrompt}</div>`;
    if (response==='SINGLE_MCQ' || response==='MULTI_MCQ') html += `<div class="preview-options">${optionsHtml || '<p class="muted">Add answer options in the builder.</p>'}</div>`;
    else if (response==='ASSERTION_REASON') html += `<div class="preview-options">${optionsHtml}</div>`;
    else if (response==='TRUE_FALSE') html += '<div class="preview-chip-row"><span>○ True</span><span>○ False</span></div>';
    else if (response==='MATCH_COLUMNS') {
      const left=data.column_a||[], right=data.column_b||[];
      html += `<div class="preview-match"><div><b>Column A</b>${left.map(x=>`<p>${esc(x.key)}. ${esc(x.text)}</p>`).join('')}</div><div><b>Column B</b>${right.map(x=>`<p>${esc(x.key)}. ${esc(x.text)}</p>`).join('')}</div></div>`;
    } else if (response==='FILL_BLANK') {
      const n=Math.max(1,Math.min(10,Number(data.blank_count||1)));
      html += `<div class="preview-chip-row">${Array.from({length:n},(_,i)=>`<span>Blank ${i+1}: __________</span>`).join('')}</div>`;
    } else if (response==='NUMERICAL') html += `<div class="preview-response-box">Enter a numerical answer${data.unit?` (${esc(data.unit)})`:''}</div>`;
    else if (response==='STEPWISE') html += `<div class="preview-step-list">${(data.steps||[]).map((x,i)=>`<p>${i+1}. ${esc(x.label)} <small>(${esc(x.marks)} marks)</small><br><span>Student working area</span></p>`).join('')}</div>`;
    else if (response==='MATH_EXPRESSION') html += '<div class="preview-response-box">Enter your mathematical expression and working.</div>';
    else if (response==='LONG') html += '<div class="preview-response-box preview-long">Long written response area</div>';
    else html += '<div class="preview-response-box">Student answer field</div>';
    html += '</div>';
    previewContent.innerHTML = html;
  };

  const markCards = type => {
    const category = getCategory(type);
    categoryEl?.querySelectorAll('[data-category]').forEach(card=>card.classList.toggle('selected',card.dataset.category===category));
    typeCardsEl.innerHTML = catalog[category].map(([key,label,desc])=>`<button type="button" class="question-type-card ${key===type?'selected':''}" data-type="${key}"><strong>${esc(label)}</strong><small>${esc(desc)}</small></button>`).join('');
  };
  const syncFields = () => {
    const type = getType();
    const capture = key => editor.querySelector(`[data-k="${key}"]`)?.value;
    if (type === 'ASSERTION_REASON') { data.assertion = capture('assertion')||''; data.reason = capture('reason')||''; options = assertionOptions; correct = {value:editor.querySelector('input[name="assertion-correct"]:checked')?.value || ''}; }
    else if (type === 'SINGLE_MCQ') captureOptions(false);
    else if (type === 'MULTI_MCQ') captureOptions(true);
    else if (type === 'TRUE_FALSE' || (stimulusTypes.includes(type) && capture('response_type')==='TRUE_FALSE')) {
      correct = {value:editor.querySelector('input[name="tf-correct"]:checked')?.value || correct.value || ''};
      options = [{key:'True',text:'True'},{key:'False',text:'False'}];
    } else if (type === 'MATCH_COLUMNS') {
      const left = [...editor.querySelectorAll('[data-left]')].map((el,i)=>({key:String.fromCharCode(65+i),text:el.value.trim()}));
      const right = [...editor.querySelectorAll('[data-right]')].map((el,i)=>({key:String(i+1),text:el.value.trim()}));
      const pairs = {}; [...editor.querySelectorAll('[data-pair]')].forEach((el,i)=>{if(el.value)pairs[left[i]?.key]=el.value;});
      data.column_a=left; data.column_b=right; correct={pairs};
    } else if (type === 'FILL_BLANK' || (stimulusTypes.includes(type) && capture('response_type')==='FILL_BLANK')) {
      const count = Math.max(1,Math.min(10,Number(capture('blank_count')||1))); data.blank_count=count;
      correct={blanks:Array.from({length:count},(_,i)=>editor.querySelector(`[data-k="blank-answer-${i}"]`)?.value.trim()||'')};
    } else if (stimulusTypes.includes(type)) {
      data.response_type = capture('response_type') || 'SHORT';
      if (type==='DATA_INTERPRETATION') {
        const headers=(capture('table_headers')||'').split('|').map(x=>x.trim()).filter(Boolean);
        const rows=(capture('table_rows')||'').split(/\r?\n/).map(line=>line.split('|').map(x=>x.trim())).filter(row=>row.some(Boolean));
        data.table={headers,rows};
      }
      const response=data.response_type;
      if(response==='SINGLE_MCQ')captureOptions(false);
      else if(response==='MULTI_MCQ')captureOptions(true);
      else if(response==='TRUE_FALSE') {correct={value:editor.querySelector('input[name="tf-correct"]:checked')?.value||''};options=[{key:'True',text:'True'},{key:'False',text:'False'}];}
      else if(response==='NUMERICAL'){correct={value:capture('stimulus_numeric')||''};data.unit=capture('stimulus_unit')||'';}
      else if(response==='MATH_EXPRESSION'){correct={expression:capture('stimulus_math_expression')||''};data.rubric=capture('stimulus_rubric')||'';}
      else if(response==='STEPWISE'){data.steps=[...editor.querySelectorAll('[data-step-label]')].map((el,i)=>({label:el.value.trim(),marks:Number(editor.querySelector(`[data-step-marks="${i}"]`)?.value||0)}));data.rubric=capture('stimulus_rubric')||'';}
      else if(response==='CUSTOM'){data.sample_answer=capture('sample_answer')||'';data.rubric=capture('stimulus_rubric')||'';}
      else if(response==='FILL_BLANK') {const count=Math.max(1,Math.min(10,Number(capture('blank_count')||1)));data.blank_count=count;correct={blanks:Array.from({length:count},(_,i)=>editor.querySelector(`[data-k="blank-answer-${i}"]`)?.value.trim()||'')};}
      else if(['ONE_WORD','VERY_SHORT','SHORT','LONG'].includes(response))data.sample_answer=capture('sample_answer')||'';
    } else if (type === 'NUMERICAL') {correct={value:capture('numeric_answer')||''};data.unit=capture('unit')||'';}
    else if (type === 'MATH_EXPRESSION') {correct={expression:capture('math_expression')||''};data.rubric=capture('rubric')||'';}
    else if (type === 'STEPWISE') {data.steps=[...editor.querySelectorAll('[data-step-label]')].map((el,i)=>({label:el.value.trim(),marks:Number(editor.querySelector(`[data-step-marks="${i}"]`)?.value||0)}));data.rubric=capture('rubric')||'';}
    else if (type === 'ONE_WORD') correct={value:capture('short_answer')||''};
    else if (['VERY_SHORT','SHORT','LONG','CUSTOM'].includes(type)) {data.sample_answer=capture('sample_answer')||'';data.rubric=capture('rubric')||'';}
    optionsField.value=JSON.stringify(options||[]); correctField.value=JSON.stringify(correct||{}); dataField.value=JSON.stringify(data||{});
    renderPreview();
  };
  const rerenderWithState = () => { syncFields(); render(); };

  categoryEl?.addEventListener('click', event=>{
    const card=event.target.closest('[data-category]'); if(!card)return;
    syncFields(); const first=catalog[card.dataset.category][0][0]; typeSelect.value=first; options=[]; correct={}; render();
  });
  typeCardsEl?.addEventListener('click',event=>{
    const card=event.target.closest('[data-type]');if(!card)return;
    const previous=getType();
    syncFields();
    const next=card.dataset.type;
    const mcqTypes=['SINGLE_MCQ','MULTI_MCQ'];
    const preserveMcqOptions=mcqTypes.includes(previous)&&mcqTypes.includes(next);
    if(!preserveMcqOptions) options=[];
    if(previous!==next) correct={};
    typeSelect.value=next;
    if(next==='ASSERTION_REASON') options=assertionOptions;
    else if(mcqTypes.includes(next)&&!options.length) options=defaultOptions();
    if(next==='TRUE_FALSE') correct={value:'True'};
    render();
  });
  editor.addEventListener('input',()=>syncFields());
  ['id_text','id_passage','id_image'].forEach(id=>document.getElementById(id)?.addEventListener('input',()=>{syncFields();}));
  document.getElementById('id_image')?.addEventListener('change',()=>renderPreview());
  editor.addEventListener('change',event=>{
    const key=event.target?.dataset?.k;
    if(key==='blank_count' || key==='response_type'){ syncFields(); render(); }
    else syncFields();
  });
  editor.addEventListener('click',event=>{
    const btn=event.target.closest('[data-action]');if(!btn)return;
    syncFields();const action=btn.dataset.action;
    if(action==='add-option'){if(options.length<8)options.push({key:String.fromCharCode(65+options.length),text:''});}
    if(action==='remove-option'){
      const responseType=stimulusTypes.includes(getType())?(data.response_type||'SHORT'):getType();
      const multi=responseType==='MULTI_MCQ';
      const selected=new Set(multi?(correct.values||[]):[correct.value].filter(Boolean));
      options.splice(Number(btn.dataset.index),1);
      const kept=options.slice();
      options=kept.map((opt,i)=>({key:String.fromCharCode(65+i),text:opt.text}));
      const remapped=kept.map((opt,i)=>selected.has(opt.key)?options[i].key:null).filter(Boolean);
      correct=multi?{values:remapped}:{value:remapped[0]||''};
    }
    if(action==='add-left'){data.column_a=data.column_a||[{key:'A',text:''},{key:'B',text:''}];if(data.column_a.length<10)data.column_a.push({key:String.fromCharCode(65+data.column_a.length),text:''});}
    if(action==='add-right'){data.column_b=data.column_b||[{key:'1',text:''},{key:'2',text:''}];if(data.column_b.length<10)data.column_b.push({key:String(data.column_b.length+1),text:''});}
    if(action==='add-step'){data.steps=data.steps||defaultSteps();if(data.steps.length<12)data.steps.push({label:`Step ${data.steps.length+1}`,marks:0});}
    if(action==='remove-step'&&data.steps?.length>2)data.steps.splice(Number(btn.dataset.index),1);
    if(action==='insert-blank'){
      const textField=document.getElementById('id_text');
      if(textField){const start=textField.selectionStart ?? textField.value.length;const end=textField.selectionEnd ?? start;textField.setRangeText('[[blank]]',start,end,'end');textField.dispatchEvent(new Event('input',{bubbles:true}));textField.focus();}
    }
    render();
  });
  form.addEventListener('submit',event=>{
    syncFields();
    if (!form.checkValidity()) {event.preventDefault();form.reportValidity();}
  });

  // Preserve legacy answers when editing a question that predates schema v2.
  if (!options.length && ['SINGLE_MCQ','MULTI_MCQ'].includes(getType())) options=defaultOptions();
  if (getType()==='ASSERTION_REASON'&&!options.length) options=[];
  render();
})();
