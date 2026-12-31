'use strict';
(()=>{
 const bin=document.getElementById('review-bin');if(!bin)return;
 const filter=document.getElementById('review-bin-filter'),message=document.getElementById('review-bin-message');
 function apply(){for(const item of bin.querySelectorAll('.review-bin-item')){
  const d=item.dataset,closed=d.condition==='cleared',snoozed=d.snoozed==='true';
  const show={open:!closed&&!snoozed,assistant:!closed&&d.assignee==='assistant',critical:!closed&&d.priority==='0',snoozed:!closed&&snoozed,closed,all:true};
  item.hidden=!show[filter.value];
 }}
 filter.addEventListener('change',apply);apply();
 bin.addEventListener('click',async event=>{
  const button=event.target.closest('button[data-review-action]');if(!button)return;
  const item=button.closest('.review-bin-item');button.disabled=true;message.textContent='Saving review status…';
  try{
   const response=await fetch('/api/research/review-bin/'+encodeURIComponent(item.dataset.id),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-Ponder-CSRF':document.querySelector('meta[name="review-bin-csrf"]').content},body:JSON.stringify({action:button.dataset.reviewAction,note:item.querySelector('.review-bin-note').value,hours:4})});
   const value=await response.json();if(!response.ok)throw Error(value.error||'Review update unavailable');
   message.textContent=value.message;location.hash='review-bin';location.reload();
  }catch(error){message.textContent=error.message;button.disabled=false;}
 });
})();
