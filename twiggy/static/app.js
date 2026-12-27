"use strict";
const $=id=>document.getElementById(id);
const money=n=>"₹"+Number(n||0).toLocaleString("en-IN",{maximumFractionDigits:2});
let token=localStorage.getItem("twiggy_token")||"", profile=null, mode="demo", busy=false, tracking=null, toolSeq=0;
let recognition=null, voiceTimer=null, reviewId="", gnaniSession=null, gnaniEnabled=false;
const headers=()=>({"Content-Type":"application/json",Authorization:"Bearer "+token});
function el(tag,cls,text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;}
async function api(path,options={}){const r=await fetch(path,{...options,headers:{...headers(),...(options.headers||{})}});const data=await r.json();if(!r.ok)throw Error(data.message||data.detail||data.error||"Request failed");return data;}
function tab(next){mode=next;$("authTabs").classList.remove("hidden");$("cancelEdit").classList.add("hidden");$("authTitle").textContent="Make it your own.";$("authSubtitle").textContent="Genie uses your profile to keep your food choices safe.";for(const key of ["demo","signup","login"])$(key+"Tab").classList.toggle("active",key===mode);$("credentials").classList.toggle("hidden",mode==="demo");$("profileFields").classList.toggle("hidden",mode==="login");$("authSubmit").textContent=mode==="demo"?"Start ordering":mode==="login"?"Log in":"Create account";$("authError").textContent="";}
for(const key of ["demo","signup","login"])$(key+"Tab").addEventListener("click",()=>tab(key));
$("editProfile").addEventListener("click",()=>{if(!profile||busy)return;stopVoice();mode="edit";$("authOverlay").classList.remove("hidden");$("authTabs").classList.add("hidden");$("credentials").classList.add("hidden");$("profileFields").classList.remove("hidden");$("cancelEdit").classList.remove("hidden");$("authTitle").textContent="Edit your preferences";$("authSubtitle").textContent="Saving changes clears the current cart and any previous checkout approval.";$("authSubmit").textContent="Save profile";$("city").value=profile.city;$("diet").value=profile.diet;$("budget").value=profile.budget;$("allergens").value=profile.allergens.join(", ");$("address").value=profile.address||"";$("city").focus();});
$("cancelEdit").addEventListener("click",()=>{$("authOverlay").classList.add("hidden");$("editProfile").focus()});
$("authForm").addEventListener("submit",async e=>{e.preventDefault();$("authSubmit").disabled=true;$("authError").textContent="";
  try {const selected={city:$("city").value,diet:$("diet").value,budget:Number($("budget").value),allergens:$("allergens").value.split(",").map(x=>x.trim()).filter(Boolean),address:$("address").value};
    const credentials={email:$("email").value,password:$("password").value};let path="/api/eval/token",body=selected;
    if(mode==="signup"){path="/api/auth/signup";body={...credentials,profile:selected}}
    if(mode==="login"){path="/api/auth/login";body=credentials}
    if(mode==="edit"){await api("/api/profile",{method:"PUT",body:JSON.stringify({...selected,latitude:profile.latitude,longitude:profile.longitude})});await enter();reviewId="";$("confirmBlock").classList.add("hidden");$("groupLink").value="";$("groupLinkBox").classList.add("hidden");groupStatus("Profile changed; any previous invite has been revoked.");message("assistant","Your saved preferences are updated. The old cart and checkout confirmation have been cleared.");return;}
    const data=await api(path,{method:"POST",body:JSON.stringify(body)});token=data.token;localStorage.setItem("twiggy_token",token);await enter();
  }catch(err){$("authError").textContent=String(err.message)}finally{$("authSubmit").disabled=false;}
});
async function enter(){profile=await api("/api/profile");$("authOverlay").classList.add("hidden");$("logout").classList.remove("hidden");$("profileBadge").textContent="● "+profile.city+" · "+profile.diet;$("profileInfo").replaceChildren(el("p","",profile.city+" · "+profile.diet),el("p","","Allergens: "+(profile.allergens.join(", ")||"None declared")),el("p","","Default budget: "+money(profile.budget)));if(profile.recent_dishes?.length)$("profileInfo").append(el("p","","Your usual: "+profile.recent_dishes[0].name));renderCart(await api("/api/cart"));$("input").focus();await refreshVoiceProvider();}
$("logout").addEventListener("click",()=>{if(tracking)tracking.abort();stopVoice();window.speechSynthesis?.cancel();localStorage.removeItem("twiggy_token");location.reload()});
function message(role,text){const wrap=el("div","message "+role);wrap.append(el("div","avatar","✳"),el("div","bubble",text));$("messages").append(wrap);$("messages").scrollTop=$("messages").scrollHeight;if(role==="assistant"&&$("speak").checked&&window.speechSynthesis&&window.SpeechSynthesisUtterance){try{const utterance=new SpeechSynthesisUtterance(text);utterance.lang=$("voiceLang").value;speechSynthesis.cancel();speechSynthesis.speak(utterance);}catch{voiceStatus("Read-aloud is unavailable. The reply is shown above.");}}return wrap;}
let lastRevision=null;
function renderCart(cart){if(lastRevision!==cart.revision)$("safetyReceipt").classList.add("hidden");lastRevision=cart.revision;const items=cart.items||[],container=$("cartItems");container.replaceChildren();$("cartCount").textContent=items.reduce((n,x)=>n+x.quantity,0)+" items";
  if(!items.length)container.append(el("div","empty","Your basket is empty. Genie will add items here."));
  for(const item of items){const line=el("div","cart-line"),left=el("div");left.append(el("h3","",item.quantity+" × "+item.name),el("div","small",item.restaurant_name+" · "+money(item.unit_price)+" each"));line.append(left,el("strong","",money(item.subtotal)));container.append(line)}
  $("total").textContent=money(cart.total);$("eta").textContent=cart.eta_minutes?cart.eta_minutes+" min":"—";$("budgetText").textContent=money(cart.budget||profile?.budget);$("budgetFill").style.width=Math.min(100,100*Number(cart.total||0)/Number(cart.budget||profile?.budget||1))+"%";
}
const tools=new Map();
function toolStart(event){$("trace").classList.remove("hidden");const detail=el("details"),summary=el("summary","",event.name.replaceAll("_"," ")+" · Running…"),pre=el("pre","",JSON.stringify(event.arguments,null,2));detail.append(summary,pre);$("toolList").append(detail);tools.set(event.name,{detail,summary,pre,args:event.arguments});$("toolCount").textContent=(++toolSeq)+" calls";$("trace").scrollTop=$("trace").scrollHeight;}
function toolResult(event){const current=tools.get(event.name);if(current){current.summary.textContent=event.name.replaceAll("_"," ")+(event.error?" · Blocked":" · Done");current.pre.textContent=JSON.stringify({arguments:current.args,result:event.result||{error:event.error}},null,2);}
}
function renderSafetyReceipt(checks){
  const receipt=$("safetyReceipt");
  if(!checks||checks.revision!==lastRevision){receipt.classList.add("hidden");return;}
  receipt.replaceChildren(el("h3","","Server-checked checkout"),
    el("p","","Diet: "+checks.diet+" · Budget cap: "+money(checks.budget)),
    el("p","","Allergen exclusions: "+(checks.allergens.join(", ")||"None declared")),
    el("p","","Availability, quantities and cart total checked. Allergen checks use catalogue declarations; cross-contact is not verified."));
  receipt.classList.remove("hidden");
}
function renderReview(event){reviewId=event.review_id;if(event.kind==="checkout"){$("confirmationText").textContent=event.high_value?"Above ₹2,000: additional confirmation required.":"Review the cart, then confirm explicitly.";$("confirmBlock").classList.remove("hidden");}}
function renderOrder(order){$("tracking").classList.remove("hidden");$("orderStatus").textContent=order.status.replaceAll("_"," ").toLowerCase().replace(/^./,x=>x.toUpperCase());$("orderId").textContent="Order "+order.order_id;$("orderStages").replaceChildren();const stages=["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"];for(const s of stages)$("orderStages").append(el("div","stage "+(stages.indexOf(s)<=stages.indexOf(order.status)?"active":""),s.replaceAll("_"," ").toLowerCase()));if(order.status==="CANCELLED")$("orderStages").append(el("div","stage active","Cancelled"));}
async function readSSE(response,handle){if(!response.ok)throw Error("Connection failed ("+response.status+")");const decoder=new TextDecoder(),reader=response.body.getReader();let buffer="";while(true){const {done,value}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});let end;while((end=buffer.indexOf("\n\n"))>=0){const packet=buffer.slice(0,end);buffer=buffer.slice(end+2);for(const line of packet.split("\n"))if(line.startsWith("data: "))handle(JSON.parse(line.slice(6)));}}}
async function watchOrder(order){if(tracking)tracking.abort();tracking=new AbortController();try{const response=await fetch("/api/orders/"+encodeURIComponent(order.order_id)+"/events",{headers:headers(),signal:tracking.signal});await readSSE(response,e=>{if(e.order)renderOrder(e.order)})}catch(err){if(err.name!=="AbortError")console.warn("Tracking stream disconnected");}}
async function send(text){text=text.trim();if(!text||busy||!token)return;stopVoice();window.speechSynthesis?.cancel();busy=true;const displayedReview=reviewId;reviewId="";$("safetyReceipt").classList.add("hidden");$("voice").disabled=true;$("send").disabled=true;$("confirmOrder").disabled=true;$("declineOrder").disabled=true;$("confirmBlock").classList.add("hidden");$("suggestions").classList.add("hidden");$("input").value="";message("user",text);
  try{const response=await fetch("/api/chat",{method:"POST",headers:headers(),body:JSON.stringify({message:text,review_id:displayedReview})});await readSSE(response,event=>{if(event.type==="tool_start")toolStart(event);if(event.type==="tool_result")toolResult(event);if(event.type==="cart")renderCart(event.cart);if(event.type==="safety_receipt")renderSafetyReceipt(event.checks);if(event.type==="review")renderReview(event);if(event.type==="message")message("assistant",event.text);if(event.type==="order"){if(tracking)tracking.abort();renderOrder(event.order);if(event.order.status==="PLACED"){$("groupLink").value="";$("groupLinkBox").classList.add("hidden");groupStatus("Order placed; any previous invite has been revoked.");}if(!["CANCELLED","DELIVERED"].includes(event.order.status))watchOrder(event.order)}});}catch(err){message("assistant","Something went wrong. Please try again.");}finally{busy=false;$("voice").disabled=false;$("send").disabled=false;$("confirmOrder").disabled=false;$("declineOrder").disabled=false;$("input").focus();}}
$("composer").addEventListener("submit",e=>{e.preventDefault();if(!recognition&&!gnaniSession)send($("input").value)});$("input").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();if(!recognition&&!gnaniSession)send($("input").value)}});$("confirmOrder").addEventListener("click",()=>send("yes"));$("declineOrder").addEventListener("click",()=>send("no"));for(const b of document.querySelectorAll("[data-prompt]"))b.addEventListener("click",()=>send(b.dataset.prompt));
async function refreshVoiceProvider(){
  try{gnaniEnabled=Boolean((await api("/api/voice/status")).gnani_enabled);}
  catch{gnaniEnabled=false;}
  $("voiceProvider").querySelector('option[value="gnani"]').disabled=!gnaniEnabled;
  $("voiceProvider").value=gnaniEnabled?"gnani":"browser";
  voiceProviderHint();
}
function voiceProviderHint(){
  voiceStatus($("voiceProvider").value==="gnani"?"Gnani: record up to 15 seconds. Stopping sends the audio to Gnani for transcription; review the text before sending.":"Browser speech: choose Indian English or Hindi and review the text before sending.");
}
$("voiceProvider").addEventListener("change",voiceProviderHint);
async function asWav(blob){
  const Audio=window.AudioContext||window.webkitAudioContext;
  const Offline=window.OfflineAudioContext||window.webkitOfflineAudioContext;
  if(!Audio||!Offline)throw Error("Audio conversion unavailable");
  const ctx=new Audio();
  try{
    const decoded=await ctx.decodeAudioData(await blob.arrayBuffer());
    const count=Math.min(15*16000,Math.floor(decoded.duration*16000));
    if(count<1)throw Error("Empty audio");
    const offline=new Offline(1,count,16000);
    const source=offline.createBufferSource();source.buffer=decoded;source.connect(offline.destination);source.start();
    const pcm=(await offline.startRendering()).getChannelData(0);
    const bytes=new ArrayBuffer(44+2*pcm.length),view=new DataView(bytes);
    const str=(offset,value)=>{for(let i=0;i<value.length;i++)view.setUint8(offset+i,value.charCodeAt(i))};
    str(0,"RIFF");view.setUint32(4,bytes.byteLength-8,true);str(8,"WAVE");str(12,"fmt ");
    view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
    view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);
    str(36,"data");view.setUint32(40,pcm.length*2,true);
    for(let i=0;i<pcm.length;i++){const x=Math.max(-1,Math.min(1,pcm[i]));view.setInt16(44+2*i,x<0?x*32768:x*32767,true);}
    return bytes;
  }finally{await ctx.close();}
}
function finishGnani(){
  const active=gnaniSession;if(!active)return;
  if(!active.recorder){stopVoice();return;}
  if(active.recorder.state==="recording"){
    clearTimeout(voiceTimer);$("voice").disabled=true;voiceStatus("Transcribing with Gnani…");
    try{active.recorder.stop()}catch{stopVoice();voiceStatus("Recording failed. Select browser speech or type.");}
  }
}
async function startGnani(){
  if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){
    voiceStatus("Audio recording is unavailable in this browser. Select browser speech or type.");return;
  }
  const active={controller:new AbortController(),base:$("input").value.trim(),stream:null,recorder:null};
  gnaniSession=active;
  $("voice").setAttribute("aria-pressed","true");$("voice").setAttribute("aria-label","Stop voice input");
  $("input").readOnly=true;$("voiceLang").disabled=true;$("voiceProvider").disabled=true;$("send").disabled=true;
  voiceStatus("Allow microphone access to record. Audio will be sent to Gnani when you finish.");
  try{
    active.stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});
    if(gnaniSession!==active){active.stream.getTracks().forEach(t=>t.stop());return;}
    const chunks=[];active.recorder=new MediaRecorder(active.stream);
    active.recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
    active.recorder.onerror=()=>{if(gnaniSession===active){stopVoice();voiceStatus("Recording failed. Select browser speech or type.");}};
    active.recorder.onstop=async()=>{
      active.stream.getTracks().forEach(t=>t.stop());
      if(gnaniSession!==active)return;
      try{
        const wav=await asWav(new Blob(chunks,{type:active.recorder.mimeType}));
        if(gnaniSession!==active)return;
        const lang=$("voiceLang").value==="hi-IN"?"hi-IN":"indic-auto";
        const data=await api("/api/voice/transcribe?language="+lang,{method:"POST",headers:{"Content-Type":"audio/wav"},body:wav,signal:active.controller.signal});
        if(gnaniSession!==active)return;
        const transcript=String(data.transcript||"").trim();
        if(transcript)$("input").value=[active.base,transcript].filter(Boolean).join(" ").slice(0,2000);
        voiceIdle();voiceStatus(transcript?"Gnani transcript ready. Review it, then press Send.":"No speech recognized. Try again, use browser speech or type.");
        if(transcript)$("input").focus();
      }catch(e){if(gnaniSession===active){voiceIdle();voiceStatus("Gnani could not transcribe this recording. Select browser speech or type.");}}
    };
    active.recorder.start();voiceStatus("Recording for Gnani… press the microphone to finish (15 seconds max).");
    voiceTimer=setTimeout(()=>{if(gnaniSession===active)finishGnani()},14500);
  }catch(e){if(gnaniSession===active){active.stream?.getTracks().forEach(t=>t.stop());voiceIdle();voiceStatus("Microphone permission denied or audio recording unavailable. Select browser speech or type.");}}
}
function voiceStatus(text){$("voiceStatus").textContent=text;}
function voiceIdle(){
  recognition=null;gnaniSession=null;clearTimeout(voiceTimer);voiceTimer=null;
  $("voice").setAttribute("aria-pressed","false");$("voice").setAttribute("aria-label","Speak a message");
  $("input").readOnly=false;$("voiceLang").disabled=false;$("voiceProvider").disabled=false;$("voice").disabled=busy;
  $("send").disabled=busy;
}
function stopVoice(){
  if(gnaniSession){const active=gnaniSession;voiceIdle();active.controller.abort();if(active.recorder?.state==="recording"){try{active.recorder.stop()}catch{}}active.stream?.getTracks().forEach(t=>t.stop());voiceStatus("Recording cancelled. You can type or try again.");return;}
  if(!recognition)return;
  const active=recognition;voiceIdle();
  try{active.abort()}catch{}
  voiceStatus("Voice stopped. Review or edit any captured text before sending.");
}
function finishVoice(){
  const active=recognition;if(!active)return;
  clearTimeout(voiceTimer);
  voiceStatus("Finishing transcription…");
  voiceTimer=setTimeout(()=>{if(recognition===active)stopVoice()},3000);
  try{active.stop()}catch{stopVoice()}
}
$("voice").addEventListener("click",()=>{
  if(busy||!token||!profile)return;
  if(gnaniSession){finishGnani();return;}
  if(recognition){finishVoice();return;}
  if(gnaniEnabled&&$("voiceProvider").value==="gnani"){startGnani();return;}
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!Recognition){voiceStatus("Voice input is not supported in this browser. You can still type.");return;}
  try{
    window.speechSynthesis?.cancel();
    const active=new Recognition(),base=$("input").value.trim();
    let captured="",partial=false;
    recognition=active;active.lang=$("voiceLang").value;active.interimResults=true;active.continuous=true;
    $("voice").setAttribute("aria-pressed","true");$("voice").setAttribute("aria-label","Stop voice input");
    $("input").readOnly=true;$("voiceLang").disabled=true;$("voiceProvider").disabled=true;$("send").disabled=true;
    voiceStatus("Listening… speak naturally, then press the microphone to finish.");
    active.onresult=e=>{
      if(recognition!==active||busy)return;
      const results=Array.from(e.results);
      captured=results.map(result=>result[0]?.transcript||"").join(" ").replace(/\s+/g," ").trim();
      partial=results.some(result=>result.isFinal===false);
      $("input").value=[base,captured].filter(Boolean).join(" ").slice(0,2000);
      if(captured){
        voiceStatus(partial?"Listening… provisional transcript; press the microphone to finish.":"Listening… press the microphone to finish.");
      }
    };
    active.onerror=e=>{
      if(recognition!==active)return;
      const errors={"not-allowed":"Microphone access was denied. Allow microphone access in browser settings.","service-not-allowed":"Speech recognition service access was denied by the browser.","audio-capture":"No working microphone was detected. Check your input device.","no-speech":"No speech was detected. Move closer to the microphone and try again.","network":"The browser speech service is unavailable. Check your connection or type."};
      voiceIdle();
      voiceStatus((errors[e.error]||"Voice input failed. Try again or type.")+(captured?" Review the captured text before sending.":""));
    };
    active.onend=()=>{
      if(recognition!==active)return;
      voiceIdle();
      voiceStatus(captured?(partial?"Partial transcript retained. Review it and correct any errors, then press Send.":"Transcript ready. Review it, then press Send."):"No transcript received. Try again or type your message.");
      if(captured)$("input").focus();
    };
    // A bounded user-initiated session avoids silently leaving the microphone on.
    voiceTimer=setTimeout(()=>{if(recognition===active)finishVoice()},60000);
    active.start();
  }catch{voiceIdle();voiceStatus("Voice input could not start. Please type or try again.");}
});
$("speak").addEventListener("change",()=>{if(!$("speak").checked)window.speechSynthesis?.cancel();});


const groupStatus=text=>{$("groupStatus").textContent=text;};
$("shareGroup").addEventListener("click",async()=>{if(!token||busy)return;$("shareGroup").disabled=true;
  try{const data=await api("/api/groups",{method:"POST"});$("groupLink").value=location.origin+"/group#invite="+encodeURIComponent(data.invite);$("groupLinkBox").classList.remove("hidden");groupStatus("Invite created. Share it only with friends you trust.");}catch(e){groupStatus(e.message)}finally{$("shareGroup").disabled=false;}});
$("copyGroup").addEventListener("click",async()=>{if(!$("groupLink").value)return;try{await navigator.clipboard.writeText($("groupLink").value);groupStatus("Link copied.");}catch{ $("groupLink").select();groupStatus("Select and copy the link manually.");}});
$("revokeGroup").addEventListener("click",async()=>{if(!token)return;try{await api("/api/groups",{method:"DELETE"});$("groupLink").value="";$("groupLinkBox").classList.add("hidden");groupStatus("Invite revoked.");}catch(e){groupStatus(e.message)}});
$("refreshGroup").addEventListener("click",async()=>{if(!token||busy)return;try{const updated=await api("/api/cart");if(updated.revision!==lastRevision){reviewId="";$("confirmBlock").classList.add("hidden");}renderCart(updated);groupStatus("Cart refreshed. Preview the latest cart before ordering.");}catch(e){groupStatus(e.message)}});
$("groupCheckout").addEventListener("click",()=>send("checkout"));

if(token)enter().catch(()=>{localStorage.removeItem("twiggy_token");token=""});
