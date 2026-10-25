'use strict';
window.SelfViewSpace=(()=>{
  const config=JSON.parse(document.getElementById('space-config').textContent);
  const byId=id=>document.getElementById(id);
  let required=false,saving=false;
  const url=path=>path.startsWith('/')&&!path.startsWith('//')?config.prefix+path:path;
  const baseURL=()=>config.base_url;
  function update(metadata){
    if(metadata)Object.assign(config,metadata);
    document.title='Self View · '+config.name;
    if(byId('space-name'))byId('space-name').textContent=config.name;
    if(byId('space-settings'))byId('space-settings').setAttribute('aria-label','空间与账号：'+config.name);
    if(byId('password-account'))byId('password-account').value=config.id;
    if(byId('login-account'))byId('login-account').value=config.id;
    if(byId('login-space'))byId('login-space').textContent=config.name+' · 使用这个空间自己的密码';
    if(byId('mcp-url'))byId('mcp-url').textContent=config.mcp_url;
  }
  function links(target){
    const container=byId(target);if(!container)return;container.replaceChildren();
    for(const space of config.spaces){const a=document.createElement('a');a.href=space.url;a.textContent=space.id===config.id?config.name+' · 当前空间':space.name;a.dataset.spaceLink='true';if(space.id===config.id)a.setAttribute('aria-current','page');container.append(a);}
  }
  function openPassword(force=false){
    required=force;byId('password-form').reset();update();byId('password-change-error').textContent='';
    byId('password-title').textContent=force?'先设置自己的密码':'修改空间密码';
    byId('password-context').textContent=config.name+(force?'：这是首次登录，请把临时密码换成只有自己知道的密码。':'：只修改这个空间的登录密码。');
    byId('password-signout').hidden=!force;byId('close-password').hidden=force;byId('password-dialog').showModal();byId('old-password').focus();
  }
  function authenticated(info){
    update(info.space);required=!!info.password_change_required;
    if(required){openPassword(true);return false;}return true;
  }
  update();
  if(byId('login-form')){
    const account=document.createElement('input');account.id='login-account';account.name='username';account.autocomplete='username';account.readOnly=true;account.tabIndex=-1;account.className='account-username';account.value=config.id;account.setAttribute('aria-label','空间账号');byId('login-form').prepend(account);
    const label=document.createElement('p');label.id='login-space';label.className='login-space-label';byId('login-form').querySelector('h2').after(label);
    const entry=document.createElement('div');entry.id='login-spaces';entry.className='space-links login-space-links';byId('login-form').append(entry);update();links('login-spaces');
    byId('space-settings').onclick=()=>{byId('space-name-input').value=config.name;byId('space-name-error').textContent='';links('space-links');byId('space-dialog').showModal();};
    byId('close-space').onclick=()=>byId('space-dialog').close();
    byId('open-password').onclick=()=>{byId('space-dialog').close();openPassword();};
    byId('close-password').onclick=()=>{if(!required&&!saving)byId('password-dialog').close();};
    byId('password-dialog').addEventListener('cancel',e=>{if(required||saving)e.preventDefault();});
    byId('password-signout').onclick=async()=>{try{await api('/api/v1/logout',{method:'POST'});location.href=config.base_url+'/';}catch(error){byId('password-change-error').textContent=error.message;}};
    byId('password-form').onsubmit=async e=>{
      e.preventDefault();if(saving)return;
      const old=byId('old-password').value,next=byId('new-password').value;
      if(next!==byId('confirm-password').value){byId('password-change-error').textContent='两次输入的新密码不一致';return;}
      if(next.length<8){byId('password-change-error').textContent='新密码至少8个字符';return;}
      saving=true;const controls=[...e.target.elements];controls.forEach(el=>el.disabled=true);byId('password-change-error').textContent='';
      try{const info=await api('/api/v1/password',{method:'PUT',body:JSON.stringify({current_password:old,new_password:next})});required=false;update(info.space);byId('password-form').reset();byId('password-dialog').close();await load();toast('当前空间密码已更新，登录已记住');}
      catch(error){byId('password-change-error').textContent=error.message;}
      finally{saving=false;controls.forEach(el=>el.disabled=false);}
    };
    byId('space-name-form').onsubmit=async e=>{
      e.preventDefault();const b=e.submitter;b.disabled=true;byId('space-name-error').textContent='';
      try{const result=await api('/api/v1/space/name',{method:'PUT',body:JSON.stringify({name:byId('space-name-input').value.trim()})});update(result.space);links('space-links');links('login-spaces');toast('当前空间名称已保存');}
      catch(error){byId('space-name-error').textContent=error.message;}finally{b.disabled=false;}
    };
  }
  return {url,baseURL,authenticated,config};
})();
