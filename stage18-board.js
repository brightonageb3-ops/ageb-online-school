(() => {
  'use strict';
  const c=document.getElementById('teaching-board');if(!c)return;
  const ctx=c.getContext('2d');if(!ctx)return;
  const color=document.getElementById('board-color'),size=document.getElementById('board-size');
  let p=null,history=[];
  function clear(){ctx.fillStyle='#fff';ctx.fillRect(0,0,c.width,c.height);}
  function save(){history.push(ctx.getImageData(0,0,c.width,c.height));if(history.length>8)history.shift();}
  function xy(e){const r=c.getBoundingClientRect();return [(e.clientX-r.left)*c.width/r.width,(e.clientY-r.top)*c.height/r.height];}
  c.addEventListener('pointerdown',e=>{
    if(p!==null||e.button!==0)return;e.preventDefault();save();p=e.pointerId;c.setPointerCapture(p);
    const [x,y]=xy(e);ctx.strokeStyle=color.value;ctx.lineWidth=Number(size.value);ctx.lineCap='round';ctx.lineJoin='round';ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+.01,y+.01);ctx.stroke();
  });
  c.addEventListener('pointermove',e=>{if(p!==e.pointerId)return;const [x,y]=xy(e);ctx.lineTo(x,y);ctx.stroke();ctx.beginPath();ctx.moveTo(x,y);});
  function end(e){if(p===e.pointerId){p=null;ctx.beginPath();}}
  for(const kind of ['pointerup','pointercancel','lostpointercapture'])c.addEventListener(kind,end);
  document.getElementById('board-clear').addEventListener('click',()=>{save();clear();});
  document.getElementById('board-undo').addEventListener('click',()=>{if(history.length)ctx.putImageData(history.pop(),0,0);});clear();
})();
