(() => {
  'use strict';
  for (const box of document.querySelectorAll('[data-practice]')) {
    const topic=box.querySelector('[data-practice-topic]'), question=box.querySelector('[data-practice-question]'), answer=box.querySelector('[data-practice-answer]'), feedback=box.querySelector('[data-practice-feedback]'), hint=box.querySelector('[data-practice-hint]');
    const rand=(a,b)=>a+Math.floor(Math.random()*(b-a+1));
    let correct=56;
    function next(){
      let a=rand(2,12), b=rand(2,12);
      switch(topic.value){
      case 'add': a=rand(10,90); b=rand(5,60); correct=a+b;question.textContent=a+' + '+b+' = ?';hint.textContent='Add the ones and tens, regrouping if needed.';break;
      case 'subtract':a=rand(20,100);b=rand(1,a);correct=a-b;question.textContent=a+' − '+b+' = ?';hint.textContent='Count the difference between the two numbers.';break;
      case 'multiply':correct=a*b;question.textContent=a+' × '+b+' = ?';hint.textContent='Add '+a+' a total of '+b+' times.';break;
      case 'divide':correct=a;question.textContent=(a*b)+' ÷ '+b+' = ?';hint.textContent='What number multiplied by '+b+' gives '+(a*b)+'?';break;
      case 'algebra':correct=a;question.textContent='x + '+b+' = '+(a+b);hint.textContent='Subtract '+b+' from both sides to find x.';break;
      }
      answer.value='';feedback.textContent='Enter an answer and check your work.';
    }
    topic.addEventListener('change',next);box.querySelector('[data-practice-next]').addEventListener('click',next);
    box.querySelector('[data-practice-form]').addEventListener('submit',e=>{
      e.preventDefault();
      if(answer.value.trim()==='')return;
      feedback.textContent=Number(answer.value)===correct?'Correct! Choose a new question when ready.':'Not quite. Try again or open the hint.';
    });next();
  }
})();
