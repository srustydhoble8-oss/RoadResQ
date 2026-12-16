let dashboard=null,selectedLocation=null,locationSource="not_captured",locationDirty=false,manualCoordinatesPending=false,passportMap=null,passportMarker=null,pendingSimulation=null,editingIncidentId=null,selectedPassportData=null,charts=[],csrfToken="",applicationStarted=false,dashboardPollingEnabled=true,currentUser=null,loginSubmitting=false,accountSubmitting=false;
let carematchMap=null,carematchLayers=null,carematchTileLayer=null,carematchResizeObserver=null,carematchRequestId=0,carematchFacilityMarkers=[];
const API_CONFIG=Object.freeze({baseUrl:window.location.origin,timeoutMs:45000});
const OPERATIONS_ROLES=["administrator","dispatcher","responder"];
const PAGE_ROLE_ACCESS={overview:OPERATIONS_ROLES,incidents:OPERATIONS_ROLES,passport:OPERATIONS_ROLES,carematch:OPERATIONS_ROLES,ambulances:["administrator","dispatcher"],timeline:OPERATIONS_ROLES,intelligence:OPERATIONS_ROLES,hardware:["administrator","responder"],analytics:["administrator","analyst"],hospitalPartner:["hospital_partner"],ambulancePartner:["ambulance_partner"]};
const titles={overview:["Operations Overview","Coordination view"],incidents:["Incident Management","Review and manage response records"],passport:["Rescue Passport","Structured location and incident information"],carematch:["CareMatch","Capability and availability intelligence"],ambulances:["Ambulance Coordination","Fleet status and assignment resources"],timeline:["Rescue Timeline","Auditable incident history"],intelligence:["Rescue Intelligence","Illustrative corridor coverage analysis"],hardware:["Hardware & Detection","Device-ready integration and simulation"],analytics:["Reports & Analytics","Database-derived operational metrics"],hospitalPartner:["Hospital Partner","Facility notifications and readiness"],ambulancePartner:["Ambulance Partner","Linked fleet and response progress"],settings:["Settings","Environment and integration status"]};
function esc(v){return v==null?"":String(v).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[c]))}
function toast(v){const t=document.getElementById("toast");t.textContent=v;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),2600)}
function cls(s){return s==="Resolved"?"resolved":s==="Verified"?"verified":s==="Response Assigned"?"assigned":"pending"}
function validCoordinates(latitude,longitude){if(latitude==null||longitude==null||typeof latitude==="boolean"||typeof longitude==="boolean"||String(latitude).trim()===""||String(longitude).trim()==="")return false;const lat=Number(latitude),lon=Number(longitude);return Number.isFinite(lat)&&Number.isFinite(lon)&&lat>=-90&&lat<=90&&lon>=-180&&lon<=180}
function apiError(message,status){const error=new Error(message);error.status=status;return error}
async function api(path,options={}){
  const method=(options.method||"GET").toUpperCase(),headers={"Accept":"application/json",...(options.headers||{})};
  if(options.body&&!headers["Content-Type"])headers["Content-Type"]="application/json";
  if(!["GET","HEAD","OPTIONS"].includes(method)&&csrfToken)headers["X-CSRF-Token"]=csrfToken;
  const controller=new AbortController(),timeoutMs=options.timeoutMs||API_CONFIG.timeoutMs;
  let timedOut=false,response,raw;
  const timeout=window.setTimeout(()=>{timedOut=true;controller.abort()},timeoutMs);
  const fetchOptions={...options,method,headers,credentials:"same-origin",signal:controller.signal};
  delete fetchOptions.timeoutMs;
  try{
    response=await fetch(new URL(path,API_CONFIG.baseUrl).toString(),fetchOptions);
    raw=await response.text();
  }catch(error){
    if(timedOut)throw apiError(`The request to ${path} timed out. Please retry.`,0);
    throw apiError(`Cannot connect to the RoadResQ backend at ${API_CONFIG.baseUrl}. Start Flask and open the application from that address.`,0);
  }finally{window.clearTimeout(timeout)}
  let body=null;
  if(raw){
    try{body=JSON.parse(raw)}
    catch(error){if(response.ok)throw apiError("The RoadResQ backend returned an invalid response.",response.status)}
  }
  if(!response.ok){
    if(response.status===401&&!path.startsWith("/api/v1/auth/")){applicationStarted=false;dashboardPollingEnabled=false;currentUser=null;showAuthGate("Your session expired. Please sign in again.")}
    const statusMessage={401:"Authentication is required. Please sign in again.",403:"You are not authorized to perform this action.",404:"The requested RoadResQ API endpoint was not found.",500:"The RoadResQ server encountered an error. Check the backend logs."}[response.status];
    throw apiError(body&&typeof body.error==="string"?body.error:statusMessage||`The request failed with HTTP ${response.status}.`,response.status);
  }
  if(!raw.trim()&&response.status===204)return{};
  if(!raw.trim()||body===null)throw apiError("The RoadResQ backend returned an empty or invalid response.",response.status);
  return body;
}
function showAuthGate(message){const gate=document.getElementById("authGate");gate.hidden=false;document.getElementById("authError").textContent=message||""}
function configureRoleAccess(roles){
  document.querySelectorAll(".nav-item[data-page], [data-page-link]").forEach(button=>{
    const page=button.dataset.page||button.dataset.pageLink,allowedRoles=PAGE_ROLE_ACCESS[page];
    button.hidden=Boolean(allowedRoles&&!allowedRoles.some(role=>roles.includes(role)));
  });
}
function startApplication(user){
  currentUser=user;
  const roles=Array.isArray(user?.roles)?user.roles:[],isAdministrator=roles.includes("administrator");
  configureRoleAccess(roles);
  document.getElementById("accountProvisioningPanel").hidden=!isAdministrator;
  if(isAdministrator)loadProvisionableRoles();
  document.getElementById("deviceForm").hidden=!isAdministrator;
  document.getElementById("roleAccessNotice").hidden=true;
  const canViewOperations=roles.some(role=>OPERATIONS_ROLES.includes(role));
  document.getElementById("newIncidentTop").hidden=!canViewOperations;
  if(!canViewOperations)dashboard=null;
  if(applicationStarted)return;
  applicationStarted=true;dashboardPollingEnabled=canViewOperations;document.getElementById("authGate").hidden=true;
  if(canViewOperations)loadDashboard();
  else if(roles.includes("analyst"))setPage("analytics");
  else if(roles.includes("hospital_partner")){setPage("hospitalPartner");loadHospitalPartner()}
  else if(roles.includes("ambulance_partner")){setPage("ambulancePartner");loadAmbulancePartner()}
  else{document.getElementById("roleAccessNotice").textContent="Your account is authenticated, but this console has no workspace for its assigned partner role. Contact an authorized administrator.";document.getElementById("roleAccessNotice").hidden=false;setPage("settings")}
  if(isAdministrator||roles.includes("responder"))loadDevices();
  else document.getElementById("deviceList").innerHTML='<p class="muted">Device records are not available for your assigned role.</p>';
}
async function refreshCsrfToken(){const data=await api("/api/v1/auth/csrf");if(typeof data.csrf_token!=="string")throw new Error("The authentication service did not return a CSRF token.");csrfToken=data.csrf_token;return csrfToken}
async function loadHospitalPartner(){
  const container=document.getElementById("hospitalPartnerContent");
  try{
    const data=await api("/api/v1/partners/hospital/dashboard");
    const notifications=data.notifications||[];
    container.innerHTML=`<div class="resource-row"><div><strong>${esc(data.profile?.name||"Hospital partner")}</strong><span>${esc(data.profile?.email||"")}</span><span>Organizations: ${esc((data.organizations||[]).map(org=>org.name).join(", ")||"No organization linked")}</span></div></div><p class="muted">${esc(data.simulation_notice||"Internal simulation only.")}</p>`+(notifications.map(n=>{
      const actions=n.status==="Prepared"||n.status==="Sent"
        ?`<button class="primary-button" type="button" onclick="acknowledgePartnerNotification(${n.id})">Acknowledge</button>
          <button class="secondary-button" type="button" onclick="declinePartnerNotification(${n.id})">Decline</button>
          <select id="readiness-${n.id}" aria-label="Readiness"><option>Ready</option><option>Preparing</option><option>Limited</option><option>Not Available</option></select>
          <button class="secondary-button" type="button" onclick="updatePartnerReadiness(${n.id})">Readiness</button>`
        :`<span class="tag">${esc(n.status)}</span>
          <select id="readiness-${n.id}" aria-label="Readiness"><option>Ready</option><option>Preparing</option><option>Limited</option><option>Not Available</option></select>
          <button class="secondary-button" type="button" onclick="updatePartnerReadiness(${n.id})">Readiness</button>`;
      return `<article class="resource-row"><div><strong>Incident RRQ-${esc(n.incident_id)}</strong><span>${esc(n.road_name||"Road unknown")} · ${n.incident_latitude!=null&&n.incident_longitude!=null?esc(n.incident_latitude)+", "+esc(n.incident_longitude):"Location unavailable"}</span><span>${esc(n.incident_description||"No incident description")}</span><span>Prepared: ${esc(n.prepared_at||"Unknown")} · Updated: ${esc(n.updated_at||n.acknowledged_at||"Unknown")}</span><span>Readiness: ${esc(n.preparedness||"Unknown")} · ${esc(n.decline_reason||"")}</span></div><div>${actions}</div></article>`;
    }).join("")||'<p class="muted">No notifications are addressed to your linked facility.</p>');
  }catch(error){container.innerHTML=`<p class="muted">${esc(error.message)}</p>`}
}
async function acknowledgePartnerNotification(id){
  try{await api(`/api/v1/partners/hospital/notifications/${id}/acknowledge`,{method:"POST",body:JSON.stringify({preparedness:"Ready"})});toast("Notification acknowledged");await loadHospitalPartner()}catch(error){toast(error.message)}
}
async function declinePartnerNotification(id){
  const reason=window.prompt("Reason for declining this notification:");
  if(!reason||!reason.trim())return;
  try{await api(`/api/v1/partners/hospital/notifications/${id}/decline`,{method:"POST",body:JSON.stringify({reason:reason.trim()})});toast("Notification declined");await loadHospitalPartner()}catch(error){toast(error.message)}
}
async function updatePartnerReadiness(id){
  const readiness=document.getElementById(`readiness-${id}`)?.value;
  try{await api(`/api/v1/partners/hospital/notifications/${id}/readiness`,{method:"PATCH",body:JSON.stringify({preparedness:readiness})});toast("Readiness updated");await loadHospitalPartner()}catch(error){toast(error.message)}
}
async function loadAmbulancePartner(){
  const container=document.getElementById("ambulancePartnerContent");
  try{
    const data=await api("/api/v1/partners/ambulance/dashboard");
    const ambulances=data.ambulances||[];
    container.innerHTML=`<div class="resource-row"><div><strong>${esc(data.profile?.name||"Ambulance partner")}</strong><span>${esc(data.profile?.email||"")}</span><span>Organizations: ${esc((data.organizations||[]).map(org=>org.name).join(", ")||"No organization linked")}</span></div></div>`+ambulances.map(a=>`<article class="resource-row"><div><strong>${esc(a.code)}</strong><span>Status: ${esc(a.status||"Unknown")} · Availability: ${esc(a.availability_status||"Unknown")}</span><span>Location: ${a.latitude!=null&&a.longitude!=null?esc(a.latitude)+", "+esc(a.longitude):"Not saved"} · Updated: ${esc(a.last_update||"Unknown")}</span></div><div><select id="availability-${a.id}" aria-label="Availability"><option>Available</option><option>Unavailable</option><option>Offline</option><option>Unknown</option></select><button class="secondary-button" type="button" onclick="updatePartnerAvailability(${a.id})">Save</button><button class="secondary-button" type="button" onclick="updatePartnerLocation(${a.id})">Use GPS</button><select id="status-${a.id}" aria-label="Response status"><option>Assigned</option><option>En Route</option><option>At Scene</option><option>Transporting</option><option>At Hospital</option><option>Offline</option><option>Unknown</option></select><button class="secondary-button" type="button" onclick="updatePartnerStatus(${a.id})">Status</button></div></article>`).join("")||(ambulances.length?'':'<p class="muted">No ambulance resources are linked to your partner account.</p>');
    const incidents=(data.incidents||[]);
    if(incidents.length)container.insertAdjacentHTML("beforeend","<h3>Assigned incidents</h3>"+incidents.map(i=>`<article class="resource-row"><div><strong>RRQ-${esc(i.id)}</strong><span>${esc(i.road_name||"Road unknown")} · ${esc(i.status||"Unknown")}</span><span>${esc(i.description||"")}</span></div><div><button class="primary-button" type="button" onclick="acceptPartnerAssignment(${i.assigned_ambulance_id},${i.id})">Accept</button><button class="secondary-button" type="button" onclick="rejectPartnerAssignment(${i.assigned_ambulance_id},${i.id})">Reject</button></div></article>`).join(""));
  }catch(error){container.innerHTML=`<p class="muted">${esc(error.message)}</p>`}
}
async function updatePartnerAvailability(id){
  const status=document.getElementById(`availability-${id}`)?.value;
  try{await api(`/api/v1/partners/ambulance/${id}/availability`,{method:"PATCH",body:JSON.stringify({availability_status:status})});toast("Availability updated");await loadAmbulancePartner()}catch(error){toast(error.message)}
}
async function updatePartnerLocation(id){
  if(!navigator.geolocation){toast("Browser GPS is unavailable");return}
  navigator.geolocation.getCurrentPosition(async position=>{
    try{await api(`/api/v1/partners/ambulance/${id}/location`,{method:"POST",body:JSON.stringify({latitude:position.coords.latitude,longitude:position.coords.longitude,accuracy:position.coords.accuracy})});toast("GPS location recorded");await loadAmbulancePartner()}catch(error){toast(error.message)}
  },error=>toast(error.message||"GPS permission was not granted"),{enableHighAccuracy:true,timeout:15000,maximumAge:0});
}
async function updatePartnerStatus(id){
  const status=document.getElementById(`status-${id}`)?.value;
  try{await api(`/api/v1/partners/ambulance/${id}/status`,{method:"PATCH",body:JSON.stringify({status:status||"Unknown"})});toast("Response status updated");await loadAmbulancePartner()}catch(error){toast(error.message)}
}
async function acceptPartnerAssignment(ambulanceId,incidentId){
  try{await api(`/api/v1/partners/ambulance/${ambulanceId}/assignments/${incidentId}/accept`,{method:"POST",body:"{}"});toast("Assignment accepted");await loadAmbulancePartner()}catch(error){toast(error.message)}
}
async function rejectPartnerAssignment(ambulanceId,incidentId){
  const reason=window.prompt("Reason for rejecting this assignment:");
  if(!reason||!reason.trim())return;
  try{await api(`/api/v1/partners/ambulance/${ambulanceId}/assignments/${incidentId}/reject`,{method:"POST",body:JSON.stringify({reason:reason.trim()})});toast("Assignment rejected");await loadAmbulancePartner()}catch(error){toast(error.message)}
}
document.getElementById("refreshHospitalPartner").addEventListener("click",loadHospitalPartner);
document.getElementById("refreshAmbulancePartner").addEventListener("click",loadAmbulancePartner);
async function initializeAuthentication(){applicationStarted=false;currentUser=null;try{await refreshCsrfToken();const data=await api("/api/v1/auth/session");if(data.user){startApplication(data.user);return}showAuthGate("")}catch(error){showAuthGate(error.message)}}
document.getElementById("loginForm").onsubmit=async event=>{
  event.preventDefault();if(loginSubmitting)return;loginSubmitting=true;
  const button=document.getElementById("loginSubmit"),errorBox=document.getElementById("authError"),originalText=button.textContent;
  button.disabled=true;button.textContent="Signing in…";button.setAttribute("aria-busy","true");errorBox.textContent="";
  const credentials={email:document.getElementById("loginEmail").value.trim(),password:document.getElementById("loginPassword").value};
  try{
    if(!csrfToken)await refreshCsrfToken();
    const login=()=>api("/api/v1/auth/login",{method:"POST",body:JSON.stringify(credentials)});
    let result;
    try{result=await login()}
    catch(error){if(error.status!==403||error.message!=="Valid X-CSRF-Token header required")throw error;await refreshCsrfToken();result=await login()}
    csrfToken=result.csrf_token;document.getElementById("loginPassword").value="";startApplication(result.user)
  }catch(error){errorBox.textContent=error.message}
  finally{loginSubmitting=false;button.disabled=false;button.textContent=originalText;button.removeAttribute("aria-busy")}
};
async function loadProvisionableRoles(){
  const select=document.getElementById("accountRole"),status=document.getElementById("accountStatus");
  try{
    const result=await api("/api/v1/admin/account-roles");
    select.innerHTML='<option value="">Select a role</option>'+result.roles.map(role=>`<option value="${esc(role.name)}">${esc(role.name.replace(/_/g," "))} — ${esc(role.description)}</option>`).join("");
  }catch(error){select.innerHTML='<option value="">Roles could not be loaded</option>';status.textContent=error.message;status.className="form-status error"}
}
function setAccountFieldError(inputId,errorId,message){
  const input=document.getElementById(inputId),output=document.getElementById(errorId);
  input.setAttribute("aria-invalid",message?"true":"false");output.textContent=message||"";
}
function passwordPolicyError(password){
  if(password.length<12)return"Use at least 12 characters.";
  if(password.length>128)return"Use no more than 128 characters.";
  const classes=[/[a-z]/.test(password),/[A-Z]/.test(password),/[0-9]/.test(password),/[^A-Za-z0-9]/.test(password)];
  return classes.filter(Boolean).length<3?"Include at least three of: lowercase, uppercase, number, or symbol.":"";
}
function validateAccountForm(){
  const name=document.getElementById("accountName").value.trim(),email=document.getElementById("accountEmail"),password=document.getElementById("accountPassword").value,confirmation=document.getElementById("accountConfirmPassword").value,role=document.getElementById("accountRole").value;
  const errors={name:name?"":"Enter the account holder’s name.",email:email.validity.valid?"":"Enter a valid email address.",password:passwordPolicyError(password),confirmation:confirmation===password?"":"Passwords do not match.",role:role?"":"Select an operations role."};
  setAccountFieldError("accountName","accountNameError",errors.name);setAccountFieldError("accountEmail","accountEmailError",errors.email);setAccountFieldError("accountPassword","accountPasswordError",errors.password);setAccountFieldError("accountConfirmPassword","accountConfirmPasswordError",errors.confirmation);setAccountFieldError("accountRole","accountRoleError",errors.role);
  return Object.values(errors).every(message=>!message);
}
document.querySelectorAll("[data-password-toggle]").forEach(button=>button.addEventListener("click",()=>{
  const input=document.getElementById(button.dataset.passwordToggle),show=input.type==="password";
  input.type=show?"text":"password";button.textContent=show?"Hide":"Show";button.setAttribute("aria-label",`${show?"Hide":"Show"} ${input.id==="accountPassword"?"password":"confirmation password"}`);
}));
function clearProvisioningStatus(){const status=document.getElementById("accountStatus");status.textContent="";status.className="form-status"}
document.getElementById("accountName").addEventListener("input",event=>{setAccountFieldError("accountName","accountNameError",event.target.value.trim()?"":"Enter the account holder’s name.");clearProvisioningStatus()});
document.getElementById("accountEmail").addEventListener("input",event=>{setAccountFieldError("accountEmail","accountEmailError",event.target.validity.valid?"":"Enter a valid email address.");clearProvisioningStatus()});
document.getElementById("accountPassword").addEventListener("input",event=>{setAccountFieldError("accountPassword","accountPasswordError",passwordPolicyError(event.target.value));clearProvisioningStatus()});
document.getElementById("accountConfirmPassword").addEventListener("input",event=>{setAccountFieldError("accountConfirmPassword","accountConfirmPasswordError",event.target.value===document.getElementById("accountPassword").value?"":"Passwords do not match.");clearProvisioningStatus()});
document.getElementById("accountRole").addEventListener("change",event=>{setAccountFieldError("accountRole","accountRoleError",event.target.value?"":"Select an operations role.");clearProvisioningStatus()});
document.getElementById("accountForm").addEventListener("submit",async event=>{
  event.preventDefault();if(accountSubmitting||!validateAccountForm())return;accountSubmitting=true;
  const button=document.getElementById("accountSubmit"),status=document.getElementById("accountStatus"),originalText=button.textContent;
  button.disabled=true;button.textContent="Creating account…";button.setAttribute("aria-busy","true");status.textContent="";status.className="form-status";
  const payload={display_name:document.getElementById("accountName").value.trim(),email:document.getElementById("accountEmail").value.trim(),password:document.getElementById("accountPassword").value,role:document.getElementById("accountRole").value};
  try{
    const result=await api("/api/v1/admin/accounts",{method:"POST",body:JSON.stringify(payload)});
    status.textContent=`${result.message}: ${result.account.display_name} (${result.account.email}), role ${result.account.role}.`;
    status.classList.add("success");event.target.reset();
    ["accountName","accountEmail","accountPassword","accountConfirmPassword","accountRole"].forEach(id=>{const errorId=id==="accountName"?"accountNameError":id==="accountEmail"?"accountEmailError":id==="accountPassword"?"accountPasswordError":id==="accountConfirmPassword"?"accountConfirmPasswordError":"accountRoleError";setAccountFieldError(id,errorId,"")});
    document.querySelectorAll("[data-password-toggle]").forEach(toggle=>{const input=document.getElementById(toggle.dataset.passwordToggle);input.type="password";toggle.textContent="Show";toggle.setAttribute("aria-label",`Show ${input.id==="accountPassword"?"password":"confirmation password"}`)});
  }catch(error){
    status.textContent=error.message;status.classList.add("error");
    if(error.status===409)setAccountFieldError("accountEmail","accountEmailError",error.message);
  }finally{accountSubmitting=false;button.disabled=false;button.textContent=originalText;button.removeAttribute("aria-busy")}
});
document.getElementById("logoutButton").onclick=async()=>{try{await api("/api/v1/auth/logout",{method:"POST"})}catch(error){toast(error.message)}csrfToken="";applicationStarted=false;dashboardPollingEnabled=false;currentUser=null;showAuthGate("You have signed out.");initializeAuthentication()};
function setPage(page){const allowedRoles=PAGE_ROLE_ACCESS[page];if(allowedRoles&&currentUser&&!allowedRoles.some(role=>currentUser.roles.includes(role)))return;if(page!=="carematch")carematchRequestId++;document.querySelectorAll(".page").forEach(e=>e.classList.toggle("active",e.id===page));document.querySelectorAll(".nav-item").forEach(e=>e.classList.toggle("active",e.dataset.page===page));document.getElementById("pageTitle").textContent=titles[page][0];document.getElementById("pageSubtitle").textContent=titles[page][1];document.getElementById("sidebar").classList.remove("open");if(page==="overview")initMap("mainMap");if(page==="ambulances")initMap("ambulanceMap");if(page==="intelligence")initMap("intelligenceMap");if(page==="passport")initPassportMap();if(page==="hospitalPartner")loadHospitalPartner();if(page==="ambulancePartner")loadAmbulancePartner();if(page==="carematch"){const id=document.getElementById("carematchIncident").value;if(id)loadHospitalMatches(id);else{clearCarematchMap();document.getElementById("carematchLocationHelp").textContent="Select an incident to show its saved location and search nearby facilities.";document.getElementById("hospitalGrid").innerHTML=""}}if(page==="analytics"){if(currentUser?.roles?.includes("analyst")&&!currentUser.roles.some(role=>["administrator","dispatcher","responder"].includes(role)))loadAnalystAnalytics();else renderAnalytics()}}
document.querySelectorAll(".nav-item").forEach(b=>b.onclick=()=>setPage(b.dataset.page));document.querySelectorAll("[data-page-link]").forEach(b=>b.onclick=()=>setPage(b.dataset.pageLink));document.getElementById("menuButton").onclick=()=>document.getElementById("sidebar").classList.toggle("open");
function openModal(id){document.getElementById(id).classList.add("open")}function closeModal(id){document.getElementById(id).classList.remove("open")}
document.querySelectorAll("[data-close-modal]").forEach(b=>b.onclick=()=>closeModal("incidentModal"));document.getElementById("newIncidentTop").onclick=()=>openModal("incidentModal");document.getElementById("createIncidentButton").onclick=()=>openModal("incidentModal");
async function loadDashboard(){
  if(!currentUser?.roles?.some(role=>OPERATIONS_ROLES.includes(role)))return;
  const errorBox=document.getElementById("dashboardError"),errorMessage=document.getElementById("dashboardErrorMessage");
  if(!dashboard)document.getElementById("metricGrid").innerHTML='<p class="muted">Loading current dashboard data…</p>';
  try{
    dashboard=await api("/api/dashboard-data");errorBox.hidden=true;dashboardPollingEnabled=true;applicationStarted=Boolean(currentUser);
    renderMetrics();renderRecent();renderTable();renderActivity();renderHospitals();renderAmbulances();renderTimelineOptions();renderAnalytics();initMap("mainMap");
  }catch(error){
    if(error.status===0||error.status===403||error.status>=500){dashboardPollingEnabled=false;if(error.status===0)applicationStarted=false}
    errorMessage.textContent=dashboard?`Dashboard refresh failed; the displayed records may be stale. ${error.message}`:`Dashboard data is unavailable. ${error.message}`;
    errorBox.hidden=false;toast(error.message);
  }
}
document.getElementById("retryDashboard").onclick=()=>{dashboardPollingEnabled=true;loadDashboard()};
function renderMetrics(){
  const i=dashboard.incidents||[],m=dashboard.metrics||{},cards=[
    ["Total incidents",i.length,"Recorded"],
    ["Active incidents",i.filter(x=>x.status!="Resolved").length,"Open records"],
    ["Verified locations",i.filter(x=>x.location_verified).length,"Authorized verification"],
    ["Registered facilities",m.registered_facilities||0,"Persisted real facility records"],
    ["Nearby facilities",m.nearby_facilities||0,"Dynamically discovered"],
    ["Verified facilities",m.verified_facilities||0,"Authorized verification"],
    ["Registered ambulance resources",m.registered_ambulance_resources||0,"Partner and test resources"],
    ["Connected partner resources",m.connected_ambulances||0,dashboard.live_ambulance_network?"Recent authenticated telemetry":"Live ambulance network not connected"],
    ["Verified available ambulances",m.available_ambulances||0,"Fresh GPS + availability"],
    ["Offline / unconnected",m.offline_ambulances||0,"Not connected"],
    ["Stale GPS",m.stale_gps_resources||0,"Requires a fresh update"],
    ["Test-only resources",m.test_ambulance_resources||0,"Excluded from operational counts"],
    ["Last data update",m.last_data_update||"Not available","Facility discovery or partner telemetry"]
  ];
  document.getElementById("metricGrid").innerHTML=cards.map(x=>`<article class="metric-card"><span>${x[0]}</span><strong>${x[1]}</strong><small>${x[2]}</small></article>`).join("");
  if(document.getElementById("partnerNetworkStatus"))document.getElementById("partnerNetworkStatus").textContent=dashboard.live_ambulance_network?"Connected":"Not connected";
}
function loc(i){return i.road_name?esc(i.road_name):i.latitude!=null?`${i.latitude}, ${i.longitude}`:"Location not captured"}
function renderRecent(){document.getElementById("recentIncidents").innerHTML=(dashboard.incidents||[]).slice(0,6).map(i=>`<tr><td><strong>#${i.id}</strong></td><td>${loc(i)}</td><td>${esc((i.created_at||"").slice(0,16))}</td><td>${i.location_verified?"Verified":"Pending"}</td><td><span class="status ${cls(i.status)}">${esc(i.status)}</span></td><td>${esc(i.hospital_name||"Not assigned")} / ${esc(i.ambulance_code||"Not assigned")}</td></tr>`).join("")||'<tr><td colspan="6">No incidents recorded.</td></tr>'}
function renderTable(){const q=(document.getElementById("incidentSearch").value||"").toLowerCase(),f=document.getElementById("incidentStatusFilter").value,rows=(dashboard.incidents||[]).filter(i=>(!f||i.status===f)&&(!q||`${i.id} ${i.user_name} ${i.road_name} ${i.description}`.toLowerCase().includes(q)));document.getElementById("incidentTable").innerHTML=rows.map(i=>`<tr><td><strong>#${i.id}</strong></td><td>${esc(i.user_name)}</td><td>${loc(i)}</td><td><span class="status ${cls(i.status)}">${esc(i.status)}</span></td><td>${esc(i.hospital_name||"—")}</td><td>${esc(i.ambulance_code||"—")}</td><td>${esc((i.created_at||"").slice(0,16))}</td><td><button class="text-button" onclick="openIncident(${i.id})">Open</button></td></tr>`).join("")||'<tr><td colspan="8">No matching incidents.</td></tr>'}
document.getElementById("incidentSearch").oninput=renderTable;document.getElementById("incidentStatusFilter").onchange=renderTable;
function locationSourceLabel(source){return({browser_gps:"Browser GPS",manual_map:"Manual map selection",manual_coordinates:"Manually entered coordinates",simulated:"Simulated; not a real location",not_captured:"Not captured",cleared:"Location cleared",unknown:"Unknown source"})[source]||"Unknown source"}
function verificationHistoryMarkup(history){return history.length?`<ol class="verification-history">${history.map(entry=>`<li><strong>${esc(entry.status)}</strong> · ${esc(entry.verified_at||"Timestamp unavailable")} · ${esc(entry.verifier_name||"System / unknown actor")}${entry.notes?`<br>${esc(entry.notes)}`:""}</li>`).join("")}</ol>`:'<p class="muted">No verification history is available.</p>'}
function locationHistoryMarkup(history){return history.length?`<ol class="location-history">${history.map(entry=>`<li>${validCoordinates(entry.latitude,entry.longitude)?`${Number(entry.latitude).toFixed(6)}, ${Number(entry.longitude).toFixed(6)}`:"No coordinates"} · ${esc(locationSourceLabel(entry.source))} · Accuracy ${entry.gps_accuracy==null?"not available":`${esc(entry.gps_accuracy)} m`} · ${esc(entry.captured_at||"Timestamp unavailable")}</li>`).join("")}</ol>`:'<p class="muted">No saved location changes are available.</p>'}
async function openIncident(id){
  try{
    editingIncidentId=id;
    selectedLocation=null;
    if(passportMarker&&passportMap){passportMap.removeLayer(passportMarker);passportMarker=null}
    const i=await api(`/api/incidents/${id}`),p=await api(`/api/incidents/${id}/passport`);
    selectedPassportData={incident:i,passport:p};
    locationSource=i.location_source||"not_captured";locationDirty=false;
    setPage("passport");
    document.getElementById("passportStatus").textContent=`${p.passport_id} · ${p.location.verification_status}`;
    document.getElementById("selectedPassport").innerHTML=
      `<span class="tag">${esc(p.location.verification_status)}</span> <span class="tag neutral">${esc(p.location_completeness.label)} · ${p.location_completeness.score}% complete</span>
       <h2>Rescue Passport ${esc(p.passport_id)}</h2>
       <dl class="passport-details">
         <dt>Incident ID</dt><dd>${esc(p.incident_id)}</dd>
         <dt>Incident timestamp</dt><dd>${esc(p.created_at||"Not recorded")}</dd>
         <dt>Last updated</dt><dd>${esc(p.updated_at||"Not recorded")}</dd>
         <dt>Data source</dt><dd>${esc(p.data_source||"Unknown")}</dd>
         <dt>Reporter</dt><dd>${esc(i.user_name||"Not recorded")}</dd>
         <dt>Description</dt><dd>${esc(i.description||"Not recorded")}</dd>
         <dt>Coordinates</dt><dd>${validCoordinates(i.latitude,i.longitude)?`${Number(i.latitude).toFixed(6)}, ${Number(i.longitude).toFixed(6)}`:"Not captured"}</dd>
         <dt>GPS accuracy</dt><dd>${i.gps_accuracy==null?"Not available":`${esc(i.gps_accuracy)} m`}</dd>
         <dt>Location source</dt><dd>${esc(locationSourceLabel(p.location.source))}</dd>
         <dt>Verification status</dt><dd>${esc(p.location.verification_status)}</dd>
         <dt>Road / direction</dt><dd>${esc(i.road_name||"Not recorded")} · ${esc(i.travel_direction||i.direction||"Not recorded")}</dd>
         <dt>Carriageway</dt><dd>${esc(i.carriageway||"Not recorded")}</dd>
         <dt>Kilometre marker</dt><dd>${esc(i.kilometre_marker||"Not recorded")}</dd>
         <dt>Nearby landmark</dt><dd>${esc(i.landmark||"Not recorded")}</dd>
         <dt>Access point</dt><dd>${esc(i.access_point||"Not recorded")}</dd>
       </dl>
       <div class="verification-controls print-hidden">
         <div><label for="verificationStatusSelect">Location verification decision</label><select id="verificationStatusSelect">${["Pending Verification","Verified","Rejected","Requires Correction"].map(status=>`<option value="${status}" ${p.location.verification_status===status?"selected":""}>${status}</option>`).join("")}</select></div>
         <div><label for="verificationNotes">Reviewer notes (required for rejection/correction)</label><textarea id="verificationNotes" maxlength="1000"></textarea></div>
         <button class="primary-button" id="saveVerification" type="button">Save verification decision</button>
         <div><label for="passportStatusSelect">Incident status</label><select id="passportStatusSelect">${["Pending Verification","Verified","Response Assigned","Resolved"].map(status=>`<option ${i.status===status?"selected":""}>${status}</option>`).join("")}</select></div>
         <button class="secondary-button" id="updateIncidentStatus" type="button">Update incident status</button>
       </div>
       <h3>Verification history</h3>${verificationHistoryMarkup(p.verification_history||[])}
       <h3>Location history</h3>${locationHistoryMarkup(p.location_history||[])}
       <p>Response: ${esc(p.response?.hospital?.name||"No hospital selected")} · ${esc(p.response?.ambulance?.code||"No ambulance assigned")}</p>`;
    document.getElementById("reporterName").value=i.user_name||"";
    document.getElementById("roadName").value=i.road_name||"";
    document.getElementById("travelDirection").value=i.travel_direction||i.direction||"";
    document.getElementById("carriageway").value=i.carriageway||"Unknown";
    document.getElementById("kilometreMarker").value=i.kilometre_marker||"";
    document.getElementById("landmark").value=i.landmark||"";
    document.getElementById("accessPoint").value=i.access_point||"";
    document.getElementById("peopleCount").value=i.people_count||"";
    document.getElementById("incidentDescription").value=i.description||"";
    document.getElementById("locationNotes").value=i.additional_location_notes||"";
    document.getElementById("createPassportButton").textContent="Update Rescue Passport";
    document.getElementById("sharePassport").disabled=false;document.getElementById("printPassport").disabled=false;
    document.getElementById("saveVerification").onclick=()=>saveLocationVerification(id);
    document.getElementById("updateIncidentStatus").onclick=()=>updateCurrentIncidentStatus(id);
    document.getElementById("passportLatitude").value="";document.getElementById("passportLongitude").value="";
    if(validCoordinates(i.latitude,i.longitude)){
      selectedLocation={latitude:i.latitude,longitude:i.longitude,gps_accuracy:i.gps_accuracy,location_source:locationSource};
      document.getElementById("passportLatitude").value=i.latitude;document.getElementById("passportLongitude").value=i.longitude;
      document.getElementById("locationStatus").textContent=`Saved ${locationSourceLabel(locationSource)} location · accuracy ${i.gps_accuracy==null?"not available":i.gps_accuracy+" m"} · verification ${p.location.verification_status}`;
      setTimeout(()=>setPassportMarker(selectedLocation,"Saved incident location"),100);
    }else{
      document.getElementById("locationStatus").textContent="No valid position is saved. Capture browser GPS or choose/enter a manual position; no default coordinates are used.";
      if(passportMap)passportMap.fitWorld();
    }
  }catch(e){toast(e.message)}
}

async function saveLocationVerification(id){
  const button=document.getElementById("saveVerification"),status=document.getElementById("verificationStatusSelect").value,notes=document.getElementById("verificationNotes").value.trim();
  button.disabled=true;button.setAttribute("aria-busy","true");
  try{
    await api(`/api/incidents/${id}/verify-location`,{method:"POST",body:JSON.stringify({verification_status:status,notes})});
    await loadDashboard();await openIncident(id);toast(`Location marked ${status}`);
  }catch(error){toast(error.message)}
  finally{button.disabled=false;button.removeAttribute("aria-busy")}
}
async function updateCurrentIncidentStatus(id){
  try{
    const status=document.getElementById("passportStatusSelect").value;
    await api(`/api/incidents/${id}/status`,{method:"PATCH",body:JSON.stringify({status})});
    await loadDashboard();await openIncident(id);toast("Incident status updated");
  }catch(e){toast(e.message)}
}
function renderActivity(){const items=[];(dashboard.incidents||[]).forEach(i=>(i.timeline||[]).forEach(e=>items.push({event:e.event,time:e.timestamp,id:i.id})));items.sort((a,b)=>String(b.time).localeCompare(String(a.time)));document.getElementById("activityFeed").innerHTML=items.slice(0,12).map(x=>`<div class="activity-item"><i class="activity-dot"></i><div><strong>${esc(x.event)}</strong><p>Incident #${x.id} · ${esc(x.time)}</p></div></div>`).join("")||'<div class="activity-item"><p>No activity yet.</p></div>'}
function renderHospitals(){if(document.getElementById("carematchIncident")?.value)return;document.getElementById("hospitalGrid").innerHTML='<p class="muted">Select an incident location to discover nearby facilities.</p>'}
function renderAmbulances(){
  const ambulances=dashboard.ambulances||[];
  const operational=ambulances.filter(a=>a.resource_class!=="Test resource");
  const tests=ambulances.filter(a=>a.resource_class==="Test resource");
  const render=a=>`<div class="resource-row"><div><strong>${esc(a.code)}</strong><span>${esc(a.provider||"Provider unknown")} · ${esc(a.type||"Vehicle type unknown")} · ${esc(a.resource_class||"Resource")}</span><span>Availability: ${esc(a.availability_status||"Unknown")} · GPS: ${esc(a.tracking_status||"Unknown")}</span><span>GPS update: ${esc(a.last_location?.recorded_at||"Never")} · Connection: ${esc(a.connection_status||"Unconnected")}</span></div><span class="tag">${esc(a.status||"Unconnected")}</span></div>`;
  document.getElementById("ambulanceGrid").innerHTML=`<p class="muted">${dashboard.live_ambulance_network?"Recent authenticated partner telemetry received. This does not independently confirm physical vehicle readiness.":"Live ambulance network not connected."}</p>`+(operational.map(render).join("")||'<p class="muted">No operational partner resources registered.</p>')+(tests.length?`<p class="muted">Test records (excluded from operational counts)</p>${tests.map(render).join("")}`:"");
}
function renderTimelineOptions(){
  const options='<option value="">Select incident</option>'+ (dashboard.incidents||[]).map(i=>`<option value="${i.id}">Incident #${i.id} · ${esc(i.user_name)}</option>`).join("");
  const timeline=document.getElementById("timelineIncident"),carematch=document.getElementById("carematchIncident"),ambulanceIncident=document.getElementById("ambulanceIncident");
  const selected={timeline:timeline.value,carematch:carematch.value,ambulance:ambulanceIncident.value};
  timeline.innerHTML=options;carematch.innerHTML=options;ambulanceIncident.innerHTML=options;
  timeline.value=selected.timeline;carematch.value=selected.carematch;ambulanceIncident.value=selected.ambulance;
  if(selected.carematch&&!carematch.value){clearCarematchMap();document.getElementById("carematchLocationHelp").textContent="The previously selected incident is no longer available. Select an incident to continue.";document.getElementById("hospitalGrid").innerHTML=""}
  if(document.getElementById("ambulanceSelect")){
    document.getElementById("ambulanceSelect").innerHTML='<option value="">Select available partner ambulance</option>'+ (dashboard.ambulances||[]).filter(a=>a.connection_status==="Connected"&&a.availability_status==="Available").map(a=>`<option value="${a.id}">${esc(a.code)} · Available</option>`).join("");
  }
}
document.getElementById("timelineIncident").onchange=async e=>{if(!e.target.value)return document.getElementById("timelineFeed").innerHTML='<p class="muted">Select an incident.</p>';try{const d=await api(`/api/incidents/${e.target.value}/timeline`);document.getElementById("timelineFeed").innerHTML=d.events.map(x=>`<div class="timeline-item"><strong>${esc(x.event)}</strong><p>${esc(x.timestamp)} · ${esc(x.source||"System")}</p></div>`).join("")||'<p class="muted">No timeline events.</p>'}catch(x){toast(x.message)}};
const maps={};
function initPassportMap(){
  if(!window.L)return;
  if(!passportMap){
    passportMap=L.map("passportMap");passportMap.fitWorld();
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",{attribution:"&copy; OpenStreetMap"}).addTo(passportMap);
    passportMap.on("click",event=>{
      selectedLocation={latitude:event.latlng.lat,longitude:event.latlng.lng,gps_accuracy:null,location_source:"manual_map"};
      locationSource="manual_map";locationDirty=true;manualCoordinatesPending=false;
      document.getElementById("passportLatitude").value=event.latlng.lat.toFixed(6);
      document.getElementById("passportLongitude").value=event.latlng.lng.toFixed(6);
      setPassportMarker(selectedLocation,"Manual map selection (not GPS)");
      document.getElementById("locationStatus").textContent=`Manual map selection staged: ${event.latlng.lat.toFixed(6)}, ${event.latlng.lng.toFixed(6)} · accuracy not available. Save the correction explicitly.`;
    });
  }
  setTimeout(()=>passportMap.invalidateSize(),50);
}
async function persistLocationForSelectedIncident(){
  if(manualCoordinatesPending){toast("Apply and validate the edited coordinates before saving the location correction.");return}
  if(!selectedLocation||!validCoordinates(selectedLocation.latitude,selectedLocation.longitude)){toast("Capture GPS or choose a valid manual location first.");return}
  if(!editingIncidentId){document.getElementById("locationStatus").textContent=`${locationSourceLabel(locationSource)} location is staged and will be saved when this new Passport is created.`;return}
  const button=document.getElementById("savePassportLocation");button.disabled=true;button.setAttribute("aria-busy","true");
  try{
    await api(`/api/incidents/${editingIncidentId}/location`,{method:"PATCH",body:JSON.stringify({latitude:selectedLocation.latitude,longitude:selectedLocation.longitude,gps_accuracy:selectedLocation.gps_accuracy,location_source:locationSource})});
    locationDirty=false;manualCoordinatesPending=false;
    await loadDashboard();await openIncident(editingIncidentId);
    toast(`Location correction saved for incident #${editingIncidentId}`);
  }catch(error){toast(error.message)}
  finally{button.disabled=false;button.removeAttribute("aria-busy")}
}
function setPassportMarker(v,label){
  if(!passportMap||!validCoordinates(v?.latitude,v?.longitude))return;
  if(passportMarker)passportMap.removeLayer(passportMarker);
  passportMarker=L.marker([Number(v.latitude),Number(v.longitude)]).addTo(passportMap).bindPopup(label).openPopup();
  passportMap.setView([Number(v.latitude),Number(v.longitude)],14);
}
document.getElementById("passportLatitude").addEventListener("input",()=>{manualCoordinatesPending=true;document.getElementById("locationStatus").textContent="Manual coordinate fields changed. Choose “Use manual coordinates” to validate and stage them."});
document.getElementById("passportLongitude").addEventListener("input",()=>{manualCoordinatesPending=true;document.getElementById("locationStatus").textContent="Manual coordinate fields changed. Choose “Use manual coordinates” to validate and stage them."});
document.getElementById("applyManualCoordinates").onclick=()=>{
  const latitude=document.getElementById("passportLatitude").value,longitude=document.getElementById("passportLongitude").value;
  if(!validCoordinates(latitude,longitude)){toast("Enter a complete, finite latitude and longitude within valid ranges.");return}
  selectedLocation={latitude:Number(latitude),longitude:Number(longitude),gps_accuracy:null,location_source:"manual_coordinates"};
  locationSource="manual_coordinates";locationDirty=true;manualCoordinatesPending=false;
  setPassportMarker(selectedLocation,"Manually entered coordinates (not GPS)");
  document.getElementById("locationStatus").textContent=`Manual coordinates staged: ${selectedLocation.latitude.toFixed(6)}, ${selectedLocation.longitude.toFixed(6)} · accuracy not available. Save the correction explicitly.`;
};
document.getElementById("savePassportLocation").onclick=persistLocationForSelectedIncident;
document.getElementById("newPassport").onclick=()=>{
  editingIncidentId=null;selectedPassportData=null;selectedLocation=null;locationSource="not_captured";locationDirty=false;manualCoordinatesPending=false;
  document.getElementById("incidentForm").reset();document.getElementById("createPassportButton").textContent="Create Rescue Passport";
  document.getElementById("selectedPassport").innerHTML='<p class="muted">New Passport. Capture GPS, enter coordinates, or select a manual map point; no default location is assumed.</p>';
  document.getElementById("passportStatus").textContent="New passport";document.getElementById("locationStatus").textContent="No location captured";
  document.getElementById("passportLatitude").value="";document.getElementById("passportLongitude").value="";
  document.getElementById("sharePassport").disabled=true;document.getElementById("printPassport").disabled=true;
  document.getElementById("shareSummaryFallback").hidden=true;
  if(passportMarker&&passportMap)passportMap.removeLayer(passportMarker);passportMarker=null;
  if(passportMap)passportMap.fitWorld();setPage("passport");
};
document.getElementById("printPassport").onclick=()=>{
  if(!selectedPassportData)return toast("Select or create a Passport before printing.");
  window.print();
};
document.getElementById("sharePassport").onclick=async()=>{
  if(!selectedPassportData)return toast("Select a Passport before copying its summary.");
  const {incident,passport}=selectedPassportData,location=passport.location;
  const summary=[
    `RoadResQ Rescue Passport ${passport.passport_id}`,
    `Incident timestamp: ${passport.created_at||"Not recorded"}`,
    `Location: ${validCoordinates(location.latitude,location.longitude)?`${Number(location.latitude).toFixed(6)}, ${Number(location.longitude).toFixed(6)}`:"Not captured"}`,
    `Accuracy: ${location.gps_accuracy==null?"Not available":`${location.gps_accuracy} m`}`,
    `Location source: ${locationSourceLabel(location.source)}`,
    `Verification: ${location.verification_status}`,
    `Road: ${incident.road_name||"Not recorded"} · Direction: ${incident.travel_direction||incident.direction||"Not recorded"}`,
    `Carriageway: ${incident.carriageway||"Not recorded"} · KM: ${incident.kilometre_marker||"Not recorded"}`,
    `Landmark: ${incident.landmark||"Not recorded"} · Access: ${incident.access_point||"Not recorded"}`,
    `Last updated: ${passport.updated_at||"Not recorded"}`,
  ].join("\n");
  try{
    if(!navigator.clipboard?.writeText)throw new Error("Clipboard access is unavailable in this browser.");
    await navigator.clipboard.writeText(summary);document.getElementById("shareSummaryFallback").hidden=true;toast("Non-identifying incident summary copied.");
  }catch(error){
    document.getElementById("shareSummaryText").value=summary;document.getElementById("shareSummaryFallback").hidden=false;
    toast("Clipboard unavailable. A non-identifying summary is displayed for manual copying.");
  }
};
document.getElementById("detectLocation").onclick=()=>{
  if(!navigator.geolocation){document.getElementById("locationStatus").textContent="This browser does not support geolocation. Select a location by clicking the map.";return}
  document.getElementById("locationStatus").textContent="Requesting location permission...";
  navigator.geolocation.getCurrentPosition(async p=>{
    if(!validCoordinates(p.coords.latitude,p.coords.longitude)||!Number.isFinite(p.coords.accuracy)||p.coords.accuracy<0){document.getElementById("locationStatus").textContent="The browser returned invalid location data. Use the map or enter coordinates manually.";return}
    selectedLocation={latitude:p.coords.latitude,longitude:p.coords.longitude,gps_accuracy:p.coords.accuracy,location_source:"browser_gps"};
    locationSource="browser_gps";locationDirty=true;manualCoordinatesPending=false;
    document.getElementById("passportLatitude").value=p.coords.latitude;document.getElementById("passportLongitude").value=p.coords.longitude;
    setPassportMarker(selectedLocation,"Browser GPS location");
    document.getElementById("locationStatus").textContent=`Browser GPS captured: ${p.coords.latitude.toFixed(6)}, ${p.coords.longitude.toFixed(6)} · accuracy ${Math.round(p.coords.accuracy)} m. Save the correction explicitly.`;
  },error=>{
    const message=error.code===1?"Location permission was denied. Allow location access in browser settings or click a position on the map.":error.code===2?"Your device could not determine a location. Check GPS/location services or click a position on the map.":"Location request timed out. Try again or click a position on the map.";
    document.getElementById("locationStatus").textContent=message;
  },{enableHighAccuracy:true,timeout:15000,maximumAge:0});
};
document.getElementById("clearLocation").onclick=async()=>{
  const previousLocation=selectedLocation,previousSource=locationSource,previousDirty=locationDirty,previousPending=manualCoordinatesPending;
  const previousLatitude=document.getElementById("passportLatitude").value,previousLongitude=document.getElementById("passportLongitude").value,previousStatus=document.getElementById("locationStatus").textContent;
  selectedLocation=null;
  if(passportMarker&&passportMap)passportMap.removeLayer(passportMarker);
  passportMarker=null;
  locationSource=editingIncidentId?"cleared":"not_captured";locationDirty=true;manualCoordinatesPending=false;
  document.getElementById("passportLatitude").value="";document.getElementById("passportLongitude").value="";
  document.getElementById("locationStatus").textContent="Location cleared from this form. Saving the Passport records the correction.";
  if(!editingIncidentId)return;
  try{
    await api(`/api/incidents/${editingIncidentId}/location`,{method:"PATCH",body:JSON.stringify({latitude:null,longitude:null,gps_accuracy:null,location_source:"cleared"})});
    locationDirty=false;await loadDashboard();await openIncident(editingIncidentId);
    toast(`Location cleared for incident #${editingIncidentId}`);
  }catch(error){
    selectedLocation=previousLocation;locationSource=previousSource;
    locationDirty=previousDirty;manualCoordinatesPending=previousPending;
    document.getElementById("passportLatitude").value=previousLatitude;document.getElementById("passportLongitude").value=previousLongitude;
    document.getElementById("locationStatus").textContent=previousStatus;
    if(previousLocation&&passportMap)setPassportMarker(previousLocation,"Saved incident location");
    toast(error.message);
  }
};
async function submitIncident(p){const r=await api("/api/incidents",{method:"POST",body:JSON.stringify(p)});await loadDashboard();toast(`Rescue Passport created · Incident #${r.incident_id}`);return r}
document.getElementById("incidentForm").onsubmit=async e=>{
  e.preventDefault();
  if(manualCoordinatesPending)return toast("Apply and validate the edited coordinates before saving the Passport.");
  const p={user_name:reporterName.value.trim(),description:incidentDescription.value.trim(),road_name:roadName.value.trim(),direction:travelDirection.value||"Unknown",travel_direction:travelDirection.value||"Unknown",carriageway:carriageway.value,landmark:landmark.value.trim(),kilometre_marker:kilometreMarker.value.trim(),access_point:accessPoint.value.trim(),additional_location_notes:locationNotes.value.trim(),people_count:peopleCount.value?Number(peopleCount.value):null,latitude:selectedLocation?.latitude??null,longitude:selectedLocation?.longitude??null,gps_accuracy:selectedLocation?.gps_accuracy??null,location_source:locationSource};
  const locationPayload={road_name:p.road_name||"Unknown",travel_direction:p.travel_direction,carriageway:p.carriageway,landmark:p.landmark,kilometre_marker:p.kilometre_marker,access_point:p.access_point,additional_location_notes:p.additional_location_notes,people_count:p.people_count,latitude:p.latitude,longitude:p.longitude,gps_accuracy:p.gps_accuracy,location_source:p.location_source};
  const button=document.getElementById("createPassportButton"),originalText=button.textContent;
  button.disabled=true;button.textContent=editingIncidentId?"Saving Passport…":"Creating Passport…";button.setAttribute("aria-busy","true");
  try{
    if(editingIncidentId){
      await api(`/api/incidents/${editingIncidentId}`,{method:"PATCH",body:JSON.stringify({user_name:p.user_name,description:p.description})});
      await api(`/api/incidents/${editingIncidentId}/location`,{method:"PATCH",body:JSON.stringify(locationPayload)});
      toast(`Incident #${editingIncidentId} updated`);
    }else{
      const result=await submitIncident(p);
      editingIncidentId=result.incident_id;
    }
    locationDirty=false;await loadDashboard();await openIncident(editingIncidentId);
  }catch(error){toast(error.message)}
  finally{button.disabled=false;button.textContent=originalText;button.removeAttribute("aria-busy")}
};
document.getElementById("quickIncidentForm").onsubmit=async e=>{e.preventDefault();try{await submitIncident({user_name:quickName.value.trim(),road_name:quickRoad.value.trim()||"Unknown",description:quickDescription.value.trim(),direction:"Unknown",carriageway:"Unknown",landmark:"",latitude:null,longitude:null,location_source:"not_captured"});e.target.reset();closeModal("incidentModal")}catch(x){toast(x.message)}};
function initMap(id){
  if(!window.L)return;
  const el=document.getElementById(id);if(!el)return;
  if(!maps[id]){
    const map=L.map(id);map.fitWorld();
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",{attribution:"&copy; OpenStreetMap"}).addTo(map);
    maps[id]={map,layer:L.layerGroup().addTo(map)};
  }
  const {map,layer}=maps[id];layer.clearLayers();const points=[];
  (dashboard?.ranked_hospitals||[]).forEach(h=>{
    if(!validCoordinates(h.latitude,h.longitude))return;
    const marker=L.circleMarker([h.latitude,h.longitude],{radius:7,color:"#0e7490",fillOpacity:.8})
      .bindPopup(`<strong>${esc(h.name||"Not available")}</strong><br>${esc(h.address||"Address not available")}<br>Capability: ${esc(h.capability_status||"Unknown")}<br>Source: ${esc(h.source||"OpenStreetMap")}`);
    marker.addTo(layer);points.push([h.latitude,h.longitude]);
  });
  (dashboard?.incidents||[]).forEach(i=>{
    if(!validCoordinates(i.latitude,i.longitude))return;
    const marker=L.circleMarker([i.latitude,i.longitude],{radius:8,color:i.status==="Resolved"?"#687789":"#c93636",fillOpacity:.9}).bindPopup(`<strong>Incident #${i.id}</strong><br>${esc(i.status)}`);
    marker.addTo(layer);points.push([i.latitude,i.longitude]);
  });
  (dashboard?.ambulances||[]).forEach(a=>{
    const gps=a.last_location;
    if(!gps||!validCoordinates(gps.latitude,gps.longitude))return;
    const marker=L.circleMarker([gps.latitude,gps.longitude],{radius:7,color:"#b7791f",fillOpacity:.8}).bindPopup(`<strong>${esc(a.code)}</strong><br>${esc(a.resource_class)}<br>GPS: ${esc(a.tracking_status)}<br>Last update: ${esc(gps.recorded_at)}`);
    marker.addTo(layer);points.push([gps.latitude,gps.longitude]);
  });
  if(points.length)map.fitBounds(L.latLngBounds(points).pad(.15),{maxZoom:13});
  setTimeout(()=>map.invalidateSize(),50);
}
document.getElementById("runSimulation").onclick=async()=>{try{const r=await api("/api/simulate-crash",{method:"POST",body:JSON.stringify({acceleration:Number(acceleration.value),rotation:Number(rotation.value),speed_change:Number(speedChange.value)})});simulationResult.innerHTML=r.alert?`<strong>Potential event detected</strong><p>${esc(r.reason)}</p>`:`<strong>No potential event detected</strong><p>${esc(r.reason)}</p>`;if(r.alert){pendingSimulation=r;simulationReason.textContent=r.reason;openModal("simulationModal")}}catch(e){toast(e.message)}};cancelSimulation.onclick=()=>{pendingSimulation=null;closeModal("simulationModal");toast("False alarm cancelled")};confirmSimulation.onclick=async()=>{if(!pendingSimulation)return;try{await submitIncident({user_name:"Software Detection Simulator",description:`PENDING POTENTIAL EVENT: ${pendingSimulation.reason}`,road_name:"Unknown",direction:"Unknown",carriageway:"Unknown",landmark:"",latitude:null,longitude:null,location_source:"simulated"});pendingSimulation=null;closeModal("simulationModal")}catch(e){toast(e.message)}};
deviceForm.onsubmit=async e=>{e.preventDefault();try{await api("/api/devices/register",{method:"POST",body:JSON.stringify({device_id:deviceId.value,name:deviceName.value})});toast("Device registered");await loadDevices();e.target.reset()}catch(e){toast(e.message)}};
async function loadDevices(){try{const d=await api("/api/devices");deviceList.innerHTML=d.map(x=>`<div class="resource-row"><div><strong>${esc(x.device_id)}</strong><span>${esc(x.name)} · ${esc(x.connection_status||"Stale")}</span><span>Health: ${esc(x.health_status||"Unknown")} · Last seen: ${esc(x.last_seen||"Never")}</span><span>Integration: ${esc(x.integration_type||"Unknown")}${x.last_error?` · Error: ${esc(x.last_error)}`:""}</span></div><button class="secondary-button" type="button" onclick="loadDeviceTelemetry('${esc(x.device_id)}')">History</button></div>`).join("")||"<p>No devices registered.</p>"}catch(e){deviceList.innerHTML=`<p>${esc(e.message)}</p>`}}
async function loadDeviceTelemetry(deviceId){
  try{
    const data=await api(`/api/v1/devices/${encodeURIComponent(deviceId)}/telemetry`);
    const rows=data.telemetry||[];
    deviceList.insertAdjacentHTML("beforeend",`<article class="panel"><div class="panel-header"><h2>Telemetry history: ${esc(deviceId)}</h2></div><div class="resource-list">${rows.map(row=>`<div class="resource-row"><div><strong>${esc(row.received_at)}</strong><span>${esc(row.validation_status||"Unverified")}${row.incident_id?` · Incident RRQ-${esc(row.incident_id)}`:""}</span></div></div>`).join("")||'<p class="muted">No telemetry has been received.</p>'}</div></article>`);
  }catch(error){toast(error.message)}
}
refreshHospitals.onclick=async()=>{const id=document.getElementById("carematchIncident").value;if(id)await loadHospitalMatches(id);else{document.getElementById("carematchLocationHelp").textContent="Select an incident to load only that incident's saved position.";clearCarematchMap()}};
carematchIncident.onchange=()=>{if(carematchIncident.value)loadHospitalMatches(carematchIncident.value);else{clearCarematchMap();document.getElementById("carematchLocationHelp").textContent="Select an incident to load only that incident's saved position.";document.getElementById("hospitalGrid").innerHTML=""}};
function setCarematchMapStatus(message){const status=document.getElementById("carematchMapStatus");if(status)status.textContent=message}
function invalidateCarematchMap(){
  if(!carematchMap)return;
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if(carematchMap&&document.getElementById("carematch").classList.contains("active")&&carematchMap.getContainer().clientWidth){
      carematchMap.invalidateSize({pan:false});
    }
  }));
}
function initCarematchMap(latitude,longitude){
  if(!window.L||!validCoordinates(latitude,longitude)||!document.getElementById("carematch").classList.contains("active"))return false;
  const container=document.getElementById("carematchMap");
  if(!carematchMap){
    if(container._leaflet_id)throw new Error("CareMatch map container is already initialized");
    carematchMap=L.map(container).setView([Number(latitude),Number(longitude)],12);
    carematchLayers=L.layerGroup().addTo(carematchMap);
    let tileBatchFailed=false;
    carematchTileLayer=L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",{attribution:"&copy; OpenStreetMap"});
    carematchTileLayer.on("loading",()=>{tileBatchFailed=false;setCarematchMapStatus("Loading OpenStreetMap map tiles…")});
    carematchTileLayer.on("tileerror",()=>{tileBatchFailed=true;setCarematchMapStatus("Map tiles could not be loaded. Check your connection; incident coordinates and facility results are separate from the basemap.")});
    carematchTileLayer.on("load",()=>{if(!tileBatchFailed)setCarematchMapStatus("")});
    carematchTileLayer.addTo(carematchMap);
    if(window.ResizeObserver){
      carematchResizeObserver=new ResizeObserver(invalidateCarematchMap);
      carematchResizeObserver.observe(container);
    }
  }else{
    carematchMap.setView([Number(latitude),Number(longitude)],12);
  }
  container.setAttribute("aria-label","Selected incident and discovered facility map");
  invalidateCarematchMap();
  return true;
}
function clearCarematchMap(){
  carematchFacilityMarkers=[];
  if(carematchResizeObserver)carematchResizeObserver.disconnect();
  if(carematchMap)carematchMap.remove();
  carematchMap=null;carematchLayers=null;carematchTileLayer=null;
  setCarematchMapStatus("");
  document.getElementById("carematchMap").setAttribute("aria-label","No incident location selected");
}
function highlightCarematchFacility(index){
  document.querySelectorAll(".hospital-card.is-selected").forEach(card=>card.classList.remove("is-selected"));
  const card=document.getElementById(`carematchFacility-${index}`);
  if(card)card.classList.add("is-selected");
}
function focusCarematchFacility(index){
  const marker=carematchFacilityMarkers[index];
  if(!marker||!carematchMap)return;
  carematchMap.panTo(marker.getLatLng());
  marker.openPopup();
  highlightCarematchFacility(index);
}
function facilityFreshness(timestamp){
  const parsed=Date.parse(String(timestamp||"").replace(" ","T"));
  if(!Number.isFinite(parsed))return"Unknown";
  return Date.now()-parsed>6*60*60*1000?"Outdated":"Current";
}
async function loadHospitalMatches(id){
  const requestId=++carematchRequestId;
  const isCurrent=()=>requestId===carematchRequestId&&document.getElementById("carematchIncident").value===String(id)&&document.getElementById("carematch").classList.contains("active");
  if(carematchLayers)carematchLayers.clearLayers();
  carematchFacilityMarkers=[];
  const help=document.getElementById("carematchLocationHelp"),grid=document.getElementById("hospitalGrid");
  grid.innerHTML="";document.getElementById("carematchSource").textContent="Source: OpenStreetMap / Overpass. Clinical capability is not inferred.";
  setCarematchMapStatus("");
  help.textContent=`Loading the saved position for incident #${id}…`;
  try{
    const incident=await api(`/api/incidents/${id}`);
    if(!isCurrent())return;
    if(!validCoordinates(incident.latitude,incident.longitude)){
      clearCarematchMap();
      const hasAnyCoordinate=incident.latitude!=null||incident.longitude!=null;
      help.innerHTML=hasAnyCoordinate
        ?`Incident #${id} has invalid or incomplete saved coordinates. Correct its location in the Rescue Passport before facility discovery. <button class="secondary-button" type="button" onclick="openIncident(${id})">Open Rescue Passport</button>`
        :`No saved position for incident #${id}. Open its Rescue Passport, capture GPS (with permission) or select a map position, then save. <button class="secondary-button" type="button" onclick="openIncident(${id})">Open Rescue Passport</button>`;
      grid.innerHTML='<p class="muted">Facility search requires this incident’s own valid coordinate pair. No other incident location will be substituted.</p>';
      return;
    }
    if(!window.L){help.textContent="The map library did not load. The saved incident position is available, but the map cannot be rendered.";return}
    if(!initCarematchMap(incident.latitude,incident.longitude)){help.textContent="CareMatch map is not visible yet. Reopen this section to display the selected incident.";return}
    carematchLayers.clearLayers();
    const incidentMarker=L.circleMarker([Number(incident.latitude),Number(incident.longitude)],{radius:9,color:"#a52f2f",fillColor:"#c93636",fillOpacity:.95,weight:2})
      .bindPopup(`<strong>Incident #${id}</strong><br>${incident.latitude}, ${incident.longitude}<br>Accuracy: ${incident.gps_accuracy==null?"Not available":esc(incident.gps_accuracy+" m")}`);
    carematchLayers.addLayer(incidentMarker);
    help.textContent=`Incident #${id} position: ${incident.latitude}, ${incident.longitude} · GPS accuracy: ${incident.gps_accuracy==null?"Not available":incident.gps_accuracy+" m"}. Searching nearby facilities…`;
    const discovered=await api(`/api/hospitals/nearby?latitude=${encodeURIComponent(incident.latitude)}&longitude=${encodeURIComponent(incident.longitude)}&radius_km=10`);
    if(!isCurrent())return;
    const facilities=(discovered.facilities||[]).filter(h=>validCoordinates(h.latitude,h.longitude));
    document.getElementById("carematchSource").textContent=`Source: ${discovered.source} · Retrieved: ${discovered.retrieved_at||discovered.fetched_at||"Not available"} · Cache: ${discovered.cache||"Unknown"}`;
    help.textContent=`${facilities.length} facilities returned within ${discovered.radius_km} km of incident #${id}. ${discovered.notice||""}`;
    if(!facilities.length){
      grid.innerHTML='<p class="muted">No hospitals were returned for this search area. This does not confirm that no facilities exist; try a wider radius or retry later.</p>';
      carematchMap.setView([incident.latitude,incident.longitude],12);
      return;
    }
    const bounds=L.latLngBounds([[Number(incident.latitude),Number(incident.longitude)]]);
    grid.innerHTML=facilities.map((h,index)=>{
      const name=h.name||"Not available";
      const category=h.facility_category||"Hospital";
      const marker=L.circleMarker([Number(h.latitude),Number(h.longitude)],{radius:8,color:"#0e7490",fillColor:"#0e7490",fillOpacity:.9})
        .bindPopup(`<strong>${esc(name)}</strong><br>${esc(category)}<br>${esc(h.distance_km)} km<br>Verification: ${esc(h.verification_status||"Unverified")}<br>Capability: ${esc(h.capability_status||"Unknown")}`);
      marker.on("click",()=>highlightCarematchFacility(index));
      carematchFacilityMarkers[index]=marker;
      carematchLayers.addLayer(marker);bounds.extend([h.latitude,h.longitude]);
      const freshness=facilityFreshness(h.last_fetched||discovered.retrieved_at);
      const capability=h.capability_status||"Unknown";
      return `<article class="hospital-card" id="carematchFacility-${index}"><span class="tag">${esc(h.verification_status||"Unverified")}</span> <span class="tag neutral">Data: ${esc(freshness)}</span><h3>${esc(name)}</h3><p>Address: ${esc(h.address||"Not available")}</p><p>Coordinates: ${Number(h.latitude).toFixed(6)}, ${Number(h.longitude).toFixed(6)}</p><p>Distance: <strong>${esc(h.distance_km)} km</strong></p><p>Category: ${esc(category)}</p><p>Phone: ${esc(h.phone||"Not available")} · Website: ${esc(h.website||"Not available")}</p><p>Clinical capability: ${esc(capability)} · Emergency service: ${esc(h.emergency_service||"Unknown")}</p><p>Source: ${esc(h.source||discovered.source)} · Retrieved: ${esc(h.last_fetched||discovered.retrieved_at||"Not available")}</p><button class="secondary-button" type="button" onclick="focusCarematchFacility(${index})">Show on map</button> <a class="secondary-button" target="_blank" rel="noopener" href="https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route=${incident.latitude}%2C${incident.longitude}%3B${h.latitude}%2C${h.longitude}">Directions</a></article>`;
    }).join("");
    carematchMap.fitBounds(bounds.pad(0.18),{maxZoom:14});
    invalidateCarematchMap();
  }catch(error){
    if(!isCurrent())return;
    help.textContent=error.status>=500||error.message.toLowerCase().includes("timed out")
      ?`OpenStreetMap discovery is temporarily unavailable: ${error.message}. Retry shortly. The incident position is still shown.`
      :`Facility discovery failed: ${error.message}`;
    grid.innerHTML='<p class="muted">No facility results are available. Use “Discover nearby facilities” above to retry. No facilities are inferred or substituted.</p>';
  }
}
async function selectHospitalForIncident(id,hospitalId){
  try{
    await api(`/api/incidents/${id}/hospital-selection`,{method:"POST",body:JSON.stringify({hospital_id:hospitalId})});
    await loadDashboard();toast("Hospital selected locally");
  }catch(e){toast(e.message)}
}
async function loadAnalystAnalytics(){
  const errorBox=document.getElementById("analyticsError"),metricsElement=document.getElementById("analyticsMetrics");
  metricsElement.innerHTML="";charts?.forEach(chart=>chart.destroy());charts=[];
  try{
    const data=await api("/api/analytics/overview"),value=key=>Number.isFinite(data[key])?data[key]:"Not reported";
    errorBox.hidden=true;document.getElementById("roadAnalyticsPanel").hidden=true;
    metricsElement.innerHTML=[
      ["Incidents",value("total_incidents"),"database records"],
      ["Registered facilities",value("hospitals"),"persisted facility records"],
      ["Available ambulances",value("available_ambulances"),"verified operational resources"],
      ["Registered ambulance resources",value("registered_ambulance_resources"),"database records"],
      ["Connected resources",value("connected_ambulances"),"recent authenticated telemetry"],
      ["Offline resources",value("offline_ambulances"),"not currently connected"],
    ].map(card=>`<article class="metric-card"><span>${esc(card[0])}</span><strong>${esc(card[1])}</strong><small>${esc(card[2])}</small></article>`).join("");
    if(window.Chart){
      const statuses=data.statuses||[];
      charts.push(new Chart(document.getElementById("statusChart"),{type:"doughnut",data:{labels:statuses.map(item=>item.status),datasets:[{data:statuses.map(item=>item.count),backgroundColor:["#b7791f","#237a57","#0e7490","#687789"]}]},options:{plugins:{legend:{position:"bottom"}},cutout:"65%"}}));
    }
  }catch(error){metricsElement.innerHTML="";errorBox.textContent=`Analytics data is unavailable. ${error.message}`;errorBox.hidden=false}
}
function renderAnalytics(){
  document.getElementById("roadAnalyticsPanel").hidden=false;document.getElementById("analyticsError").hidden=true;
  if(!window.Chart||!dashboard)return;
  const i=dashboard.incidents||[],statuses=["Pending Verification","Verified","Response Assigned","Resolved"],counts=statuses.map(s=>i.filter(x=>x.status===s).length),roads={},metrics=dashboard.metrics||{},available=metrics.available_ambulances||0,facilities=metrics.registered_facilities||0,mapRecords=i.filter(x=>validCoordinates(x.latitude,x.longitude)).length;
  i.forEach(x=>{const r=x.road_name||"Unknown";roads[r]=(roads[r]||0)+1});
  analyticsMetrics.innerHTML=[["Incidents",i.length,"database records"],["Resolved",counts[3],"completed"],["Active",i.length-counts[3],"open"],["Available ambulances",available,"fresh authenticated GPS + availability"],["Registered facilities",facilities,"persisted real facility records"],["Map records",mapRecords,"valid saved positions"]].map(x=>`<article class="metric-card"><span>${x[0]}</span><strong>${x[1]}</strong><small>${x[2]}</small></article>`).join("");
  charts?.forEach(c=>c.destroy());charts=[];
  const c1=document.getElementById("statusChart"),c2=document.getElementById("roadChart"),c3=document.getElementById("coverageChart");
  if(c1)charts.push(new Chart(c1,{type:"doughnut",data:{labels:statuses,datasets:[{data:counts,backgroundColor:["#b7791f","#237a57","#0e7490","#687789"]}]},options:{plugins:{legend:{position:"bottom"}},cutout:"65%"}}));
  if(c2)charts.push(new Chart(c2,{type:"bar",data:{labels:Object.keys(roads),datasets:[{label:"Incidents",data:Object.values(roads),backgroundColor:"#0e7490"}]},options:{plugins:{legend:{display:false}},scales:{y:{beginAtZero:true,ticks:{precision:0}}}}}));
  if(c3)charts.push(new Chart(c3,{type:"bar",data:{labels:["Incidents","Available ambulances","Facilities"],datasets:[{data:[i.length,available,facilities],backgroundColor:["#c93636","#237a57","#0e7490"]}]},options:{indexAxis:"y",plugins:{legend:{display:false}},scales:{x:{beginAtZero:true,ticks:{precision:0}}}}}))
}
assignAmbulance.onclick=async()=>{
  const incidentId=ambulanceIncident.value,ambulanceId=ambulanceSelect.value;
  if(!incidentId||!ambulanceId)return toast("Select an incident and available ambulance");
  try{
    await api(`/api/incidents/${incidentId}/assign-ambulance`,{method:"POST",body:JSON.stringify({ambulance_id:Number(ambulanceId)})});
    await loadDashboard();toast("Ambulance assignment saved locally");
  }catch(e){toast(e.message)}
};
prepareNotification.onclick=async()=>{
  const incidentId=ambulanceIncident.value;if(!incidentId)return toast("Select an incident");
  try{
    const passport=await api(`/api/incidents/${incidentId}/passport`);
    const hospitalId=passport.response?.hospital?.id;
    if(!hospitalId)return toast("Select a hospital in CareMatch first");
    const result=await api(`/api/incidents/${incidentId}/notifications`,{method:"POST",body:JSON.stringify({hospital_id:hospitalId})});
    document.getElementById("handshakeStatus").innerHTML=`<span class="tag">Local simulation</span><p><strong>Notification prepared</strong></p><p>${esc(result.packet.hospital.name)} · Status: Prepared</p><button class="secondary-button" type="button" onclick="acknowledgeNotification(${incidentId})">Simulate hospital acknowledgement</button>`;
    await loadDashboard();
  }catch(e){toast(e.message)}
};
async function acknowledgeNotification(incidentId){
  try{
    await api(`/api/incidents/${incidentId}/acknowledgements`,{method:"POST",body:JSON.stringify({preparedness:"Ready"})});
    document.getElementById("handshakeStatus").innerHTML=`<span class="tag">Simulated acknowledgement</span><p><strong>Hospital simulation recorded</strong></p><p>Preparedness: Ready · Acknowledgement time saved locally</p>`;
    await loadDashboard();toast("Simulated hospital acknowledgement saved");
  }catch(e){toast(e.message)}
}
initializeAuthentication();
setInterval(()=>{if(applicationStarted&&dashboardPollingEnabled&&currentUser?.roles?.some(role=>OPERATIONS_ROLES.includes(role)))loadDashboard()},15000);
