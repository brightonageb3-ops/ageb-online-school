(() => {
  'use strict';
  document.getElementById('stage18-print')?.addEventListener('click',()=>window.print());
  function tick(){
    for(const el of document.querySelectorAll('[data-next-lesson]')){
      const start=Date.parse(el.dataset.nextLesson),end=Date.parse(el.dataset.lessonEnd),now=Date.now();
      if(!Number.isFinite(start)||!Number.isFinite(end))continue;
      const m=Math.ceil((start-now)/60000);
      el.textContent=now>=end?'Scheduled time ended':now>=start?'Scheduled lesson time now':m>=1440?'Starts in '+Math.floor(m/1440)+'d '+Math.floor(m%1440/60)+'h':m>=60?'Starts in '+Math.floor(m/60)+'h '+m%60+'m':'Starts in '+m+' min';
    }
  }
  tick();if(document.querySelector('[data-next-lesson]'))setInterval(tick,30000);
})();
