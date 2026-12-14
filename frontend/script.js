let dashboard=null,selectedLocation=null,passportMap=null,passportMarker=null,pendingSimulation=null,editingIncidentId=null,charts=[],csrfToken="",applicationStarted=false;
let carematchMap=null,carematchLayers=null,carematchTileLayer=null,carematchResizeObserver=null,carematchRequestId=0,carematchFacilityMarkers=[];
const titles={overview:["Operations Overview","Coordination view"],incidents:["Incident Management","Review and manage response records"],passport:["Rescue Passport","Structured location and incident information"],carematch:["CareMatch","Capability and availability intelligence"],ambulances:["Ambulance Coordination","Fleet status and assignment resources"],timeline:["Rescue Timeline","Auditable incident history"],intelligence:["Rescue Intelligence","Illustrative corridor coverage analysis"],hardware:["Hardware & Detection","Device-ready integration and simulation"],analytics:["Reports & Analytics","Database-derived operational metrics"],settings:["Settings","Environment and integration status"]};
function esc(v){return v==null?"":String(v).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[c]))}
function toast(v){const t=document.getElementById("toast");t.textContent=v;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),2600)}
function cls(s){return s==="Resolved"?"resolved":s==="Verified"?"verified":s==="Response Assigned"?"assigned":"pending"}
function validCoordinates(latitude,longitude){if(latitude==null||longitude==null)return false;const lat=Number(latitude),lon=Number(longitude);return Number.isFinite(lat)&&Number.isFinite(lon)&&lat>=-90&&lat<=90&&lon>=-180&&lon<=180}
async function api(p,o={}){const method=(o.method||"GET").toUpperCase(),headers={"Content-Type":"application/json",...(o.headers||{})};if(!["GET","HEAD","OPTIONS"].includes(method)&&csrfToken)headers["X-CSRF-Token"]=csrfToken;const r=await fetch(p,{...o,headers}),b=await r.json().catch(()=>({}));if(r.status===401&&!p.startsWith("/api/v1/auth/"))showAuthGate("Your session expired. Please sign in again.");if(!r.ok){const error=new Error(b.error||"Request failed");error.status=r.status;throw error}return b}
function showAuthGate(message){const gate=document.getElementById("authGate");gate.hidden=false;document.getElementById("authError").textContent=message||""}
function startApplication(){if(applicationStarted)return;applicationStarted=true;document.getElementById("authGate").hidden=true;loadDashboard();loadDevices()}
async function initializeAuthentication(){try{const csrfResponse=await fetch("/api/v1/auth/csrf"),csrfData=await csrfResponse.json();if(!csrfResponse.ok)throw new Error(csrfData.error||"Authentication service is unavailable.");csrfToken=csrfData.csrf_token;const response=await fetch("/api/v1/auth/session"),data=await response.json();if(response.ok&&data.user){startApplication();return}if(!response.ok)throw new Error(data.error||"Authentication service is unavailable.");showAuthGate("")}catch(error){showAuthGate(error.message)}}
document.getElementById("loginForm").onsubmit=async event=>{event.preventDefault();const button=event.target.querySelector("button[type=submit]");button.disabled=true;document.getElementById("authError").textContent="";try{const response=await fetch("/api/v1/auth/login",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrfToken},body:JSON.stringify({email:document.getElementById("loginEmail").value,password:document.getElementById("loginPassword").value})}),data=await response.json();if(!response.ok)throw new Error(data.error||"Sign-in failed.");csrfToken=data.csrf_token;document.getElementById("loginPassword").value="";startApplication()}catch(error){document.getElementById("authError").textContent=error.message}finally{button.disabled=false}};
document.getElementById("logoutButton").onclick=async()=>{try{await api("/api/v1/auth/logout",{method:"POST"})}catch(error){toast(error.message)}csrfToken="";applicationStarted=false;showAuthGate("You have signed out.");initializeAuthentication()};
function setPage(page){if(page!=="carematch")carematchRequestId++;document.querySelectorAll(".page").forEach(e=>e.classList.toggle("active",e.id===page));document.querySelectorAll(".nav-item").forEach(e=>e.classList.toggle("active",e.dataset.page===page));document.getElementById("pageTitle").textContent=titles[page][0];document.getElementById("pageSubtitle").textContent=titles[page][1];document.getElementById("sidebar").classList.remove("open");if(page==="overview")initMap("mainMap");if(page==="ambulances")initMap("ambulanceMap");if(page==="intelligence")initMap("intelligenceMap");if(page==="passport")initPassportMap();if(page==="carematch"){const id=document.getElementById("carematchIncident").value;if(id)loadHospitalMatches(id);else{clearCarematchMap();document.getElementById("carematchLocationHelp").textContent="Select an incident to show its saved location and search nearby facilities.";document.getElementById("hospitalGrid").innerHTML=""}}if(page==="analytics")renderAnalytics()}
document.querySelectorAll(".nav-item").forEach(b=>b.onclick=()=>setPage(b.dataset.page));document.querySelectorAll("[data-page-link]").forEach(b=>b.onclick=()=>setPage(b.dataset.pageLink));document.getElementById("menuButton").onclick=()=>document.getElementById("sidebar").classList.toggle("open");
function openModal(id){document.getElementById(id).classList.add("open")}function closeModal(id){document.getElementById(id).classList.remove("open")}
document.querySelectorAll("[data-close-modal]").forEach(b=>b.onclick=()=>closeModal("incidentModal"));document.getElementById("newIncidentTop").onclick=()=>openModal("incidentModal");document.getElementById("createIncidentButton").onclick=()=>openModal("incidentModal");
async function loadDashboard(){try{dashboard=await api("/api/dashboard-data");renderMetrics();renderRecent();renderTable();renderActivity();renderHospitals();renderAmbulances();renderTimelineOptions();renderAnalytics();initMap("mainMap")}catch(e){toast(e.message)}}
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
async function openIncident(id){
  try{
    editingIncidentId=id;
    selectedLocation=null;
    if(passportMarker&&passportMap){passportMap.removeLayer(passportMarker);passportMarker=null}
    const i=await api(`/api/incidents/${id}`),p=await api(`/api/incidents/${id}/passport`);
    setPage("passport");
    document.getElementById("passportStatus").textContent=`${p.passport_id} · ${i.status}`;
    document.getElementById("selectedPassport").innerHTML=
      `<span class="tag">${p.location_completeness.label}</span>
       <p><strong>${p.passport_id}</strong></p>
       <p>GPS: ${validCoordinates(i.latitude,i.longitude)?`${i.latitude}, ${i.longitude}`:"Not captured / invalid"} · Accuracy: ${i.gps_accuracy==null?"Unknown":i.gps_accuracy+" m"}</p>
       <p>Location source: ${esc(i.location_source||"Unknown")} · Verified: ${i.location_verified?"Yes":"No"}</p>
       <p>Hospital: ${esc(p.response?.hospital?.name||"Not assigned")} · Ambulance: ${esc(p.response?.ambulance?.code||"Not assigned")}</p>
       <p>Completeness: ${p.location_completeness.score}%</p>
       <div class="location-actions">
         <button class="secondary-button" type="button" onclick="verifyCurrentLocation(${id},true)">Verify location</button>
         <select id="passportStatusSelect"><option ${i.status==="Pending Verification"?"selected":""}>Pending Verification</option><option ${i.status==="Verified"?"selected":""}>Verified</option><option ${i.status==="Response Assigned"?"selected":""}>Response Assigned</option><option ${i.status==="Resolved"?"selected":""}>Resolved</option></select>
         <button class="primary-button" type="button" onclick="updateCurrentIncidentStatus(${id})">Update status</button>
       </div>`;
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
    if(validCoordinates(i.latitude,i.longitude)){selectedLocation={latitude:i.latitude,longitude:i.longitude,gps_accuracy:i.gps_accuracy};document.getElementById("locationStatus").textContent=`Saved position: ${i.latitude}, ${i.longitude} · accuracy ${i.gps_accuracy==null?"not available":i.gps_accuracy+" m"}`;setTimeout(()=>setPassportMarker(selectedLocation,"Saved incident location"),100)}
    else{document.getElementById("locationStatus").textContent="No valid position is saved for this incident. Capture GPS or click a map location."}
  }catch(e){toast(e.message)}
}

async function verifyCurrentLocation(id,verified){
  try{
    await api(`/api/incidents/${id}/verify-location`,{method:"POST",body:JSON.stringify({verified})});
    await loadDashboard();await openIncident(id);toast("Location verification updated");
  }catch(e){toast(e.message)}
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
function initPassportMap(){if(!window.L)return;if(!passportMap){passportMap=L.map("passportMap").setView([0,0],2);L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",{attribution:"&copy; OpenStreetMap"}).addTo(passportMap);passportMap.on("click",async e=>{selectedLocation={latitude:e.latlng.lat,longitude:e.latlng.lng,gps_accuracy:null};setPassportMarker(selectedLocation,"Manually selected location");document.getElementById("locationStatus").textContent=`Map pin selected: ${e.latlng.lat.toFixed(5)}, ${e.latlng.lng.toFixed(5)} · accuracy not available`;await persistLocationForSelectedIncident("Manual map selection")})}setTimeout(()=>passportMap.invalidateSize(),50)}
async function persistLocationForSelectedIncident(source){
  if(!editingIncidentId||!selectedLocation)return;
  try{
    await api(`/api/incidents/${editingIncidentId}/location`,{method:"PATCH",body:JSON.stringify({...selectedLocation,location_source:source})});
    await loadDashboard();
    await openIncident(editingIncidentId);
    if(document.getElementById("carematch").classList.contains("active")&&document.getElementById("carematchIncident").value===String(editingIncidentId))loadHospitalMatches(editingIncidentId);
  }catch(error){toast(error.message)}
}
function setPassportMarker(v,label){if(passportMarker)passportMap.removeLayer(passportMarker);passportMarker=L.marker([v.latitude,v.longitude]).addTo(passportMap).bindPopup(label).openPopup();passportMap.setView([v.latitude,v.longitude],14)}
document.getElementById("detectLocation").onclick=()=>{
  if(!navigator.geolocation){document.getElementById("locationStatus").textContent="This browser does not support geolocation. Select a location by clicking the map.";return}
  document.getElementById("locationStatus").textContent="Requesting location permission...";
  navigator.geolocation.getCurrentPosition(async p=>{
    selectedLocation={latitude:p.coords.latitude,longitude:p.coords.longitude,gps_accuracy:p.coords.accuracy};
    setPassportMarker(selectedLocation,"Browser GPS location");
    document.getElementById("locationStatus").textContent=`GPS captured: ${p.coords.latitude.toFixed(5)}, ${p.coords.longitude.toFixed(5)} · accuracy ${Math.round(p.coords.accuracy)} m`;
    await persistLocationForSelectedIncident("Browser geolocation");
  },error=>{
    const message=error.code===1?"Location permission was denied. Allow location access in browser settings or click a position on the map.":error.code===2?"Your device could not determine a location. Check GPS/location services or click a position on the map.":"Location request timed out. Try again or click a position on the map.";
    document.getElementById("locationStatus").textContent=message;
  },{enableHighAccuracy:true,timeout:15000,maximumAge:0});
};
document.getElementById("clearLocation").onclick=async()=>{
  const previousLocation=selectedLocation;
  selectedLocation=null;
  if(passportMarker&&passportMap)passportMap.removeLayer(passportMarker);
  passportMarker=null;
  document.getElementById("locationStatus").textContent="No location captured. Click the map to select one.";
  if(!editingIncidentId)return;
  try{
    await api(`/api/incidents/${editingIncidentId}/location`,{method:"PATCH",body:JSON.stringify({latitude:null,longitude:null,gps_accuracy:null,location_source:"User cleared location"})});
    await loadDashboard();
    await openIncident(editingIncidentId);
    toast(`Location cleared for incident #${editingIncidentId}`);
  }catch(error){
    selectedLocation=previousLocation;
    if(previousLocation&&passportMap)setPassportMarker(previousLocation,"Saved incident location");
    toast(error.message);
  }
};
async function submitIncident(p){const r=await api("/api/incidents",{method:"POST",body:JSON.stringify(p)});await loadDashboard();toast(`Rescue Passport created · Incident #${r.incident_id}`);return r}
document.getElementById("incidentForm").onsubmit=async e=>{
  e.preventDefault();
  const p={user_name:reporterName.value.trim(),description:incidentDescription.value.trim(),road_name:roadName.value.trim(),direction:travelDirection.value||"Unknown",travel_direction:travelDirection.value||"Unknown",carriageway:carriageway.value,landmark:landmark.value.trim(),kilometre_marker:kilometreMarker.value.trim(),access_point:accessPoint.value.trim(),additional_location_notes:locationNotes.value.trim(),people_count:peopleCount.value?Number(peopleCount.value):null,latitude:selectedLocation?.latitude??null,longitude:selectedLocation?.longitude??null,gps_accuracy:selectedLocation?.gps_accuracy??null,location_source:selectedLocation?"GPS or manual map pin":"User entered"};
  try{
    if(editingIncidentId){
      await api(`/api/incidents/${editingIncidentId}`,{method:"PATCH",body:JSON.stringify(p)});
      await api(`/api/incidents/${editingIncidentId}/location`,{method:"PATCH",body:JSON.stringify(p)});
      toast(`Incident #${editingIncidentId} updated`);
    }else{
      const r=await submitIncident(p);
      editingIncidentId=r.incident_id;
      await api(`/api/incidents/${r.incident_id}/location`,{method:"PATCH",body:JSON.stringify(p)});
    }
    await loadDashboard();
    await openIncident(editingIncidentId);
  }catch(x){toast(x.message)}
};
document.getElementById("quickIncidentForm").onsubmit=async e=>{e.preventDefault();try{await submitIncident({user_name:quickName.value.trim(),road_name:quickRoad.value.trim(),description:quickDescription.value.trim(),direction:"Unknown",carriageway:"Unknown",landmark:"",latitude:null,longitude:null});e.target.reset();closeModal("incidentModal")}catch(x){toast(x.message)}};
function initMap(id){
  if(!window.L)return;
  const el=document.getElementById(id);if(!el)return;
  if(!maps[id]){
    const map=L.map(id).setView([0,0],2);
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
document.getElementById("runSimulation").onclick=async()=>{try{const r=await api("/api/simulate-crash",{method:"POST",body:JSON.stringify({acceleration:Number(acceleration.value),rotation:Number(rotation.value),speed_change:Number(speedChange.value)})});simulationResult.innerHTML=r.alert?`<strong>Potential event detected</strong><p>${esc(r.reason)}</p>`:`<strong>No potential event detected</strong><p>${esc(r.reason)}</p>`;if(r.alert){pendingSimulation=r;simulationReason.textContent=r.reason;openModal("simulationModal")}}catch(e){toast(e.message)}};cancelSimulation.onclick=()=>{pendingSimulation=null;closeModal("simulationModal");toast("False alarm cancelled")};confirmSimulation.onclick=async()=>{if(!pendingSimulation)return;try{await submitIncident({user_name:"Software Detection Simulator",description:`PENDING POTENTIAL EVENT: ${pendingSimulation.reason}`,road_name:"Unknown",direction:"Unknown",carriageway:"Unknown",landmark:"",latitude:null,longitude:null});pendingSimulation=null;closeModal("simulationModal")}catch(e){toast(e.message)}};
deviceForm.onsubmit=async e=>{e.preventDefault();try{await api("/api/devices/register",{method:"POST",body:JSON.stringify({device_id:deviceId.value,name:deviceName.value})});toast("Device registered");await loadDevices();e.target.reset()}catch(e){toast(e.message)}};
async function loadDevices(){try{const d=await api("/api/devices");deviceList.innerHTML=d.map(x=>`<div class="resource-row"><div><strong>${esc(x.device_id)}</strong><span>${esc(x.name)} · ${esc(x.status)}</span></div><span class="tag">${esc(x.last_seen||"Never seen")}</span></div>`).join("")||"<p>No devices registered.</p>"}catch(e){deviceList.innerHTML=`<p>${esc(e.message)}</p>`}}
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
    grid.innerHTML='<p class="muted">No facility results are available. Retry the search after checking the data source connection.</p>';
  }
}
async function selectHospitalForIncident(id,hospitalId){
  try{
    await api(`/api/incidents/${id}/hospital-selection`,{method:"POST",body:JSON.stringify({hospital_id:hospitalId})});
    await loadDashboard();toast("Hospital selected locally");
  }catch(e){toast(e.message)}
}
function renderAnalytics(){if(!window.Chart||!dashboard)return;const i=dashboard.incidents||[],statuses=["Pending Verification","Verified","Response Assigned","Resolved"],counts=statuses.map(s=>i.filter(x=>x.status===s).length),roads={},metrics=dashboard.metrics||{},available=metrics.available_ambulances||0,facilities=metrics.registered_facilities||0,mapRecords=i.filter(x=>validCoordinates(x.latitude,x.longitude)).length;i.forEach(x=>{const r=x.road_name||"Unknown";roads[r]=(roads[r]||0)+1});analyticsMetrics.innerHTML=[["Incidents",i.length,"database records"],["Resolved",counts[3],"completed"],["Active",i.length-counts[3],"open"],["Available ambulances",available,"fresh authenticated GPS + availability"],["Registered facilities",facilities,"persisted real facility records"],["Map records",mapRecords,"valid saved positions"]].map(x=>`<article class="metric-card"><span>${x[0]}</span><strong>${x[1]}</strong><small>${x[2]}</small></article>`).join("");charts?.forEach(c=>c.destroy());charts=[];const c1=document.getElementById("statusChart"),c2=document.getElementById("roadChart"),c3=document.getElementById("coverageChart");if(c1)charts.push(new Chart(c1,{type:"doughnut",data:{labels:statuses,datasets:[{data:counts,backgroundColor:["#b7791f","#237a57","#0e7490","#687789"]}]},options:{plugins:{legend:{position:"bottom"}},cutout:"65%"}}));if(c2)charts.push(new Chart(c2,{type:"bar",data:{labels:Object.keys(roads),datasets:[{label:"Incidents",data:Object.values(roads),backgroundColor:"#0e7490"}]},options:{plugins:{legend:{display:false}},scales:{y:{beginAtZero:true,ticks:{precision:0}}}}}));if(c3)charts.push(new Chart(c3,{type:"bar",data:{labels:["Incidents","Available ambulances","Facilities"],datasets:[{data:[i.length,available,facilities],backgroundColor:["#c93636","#237a57","#0e7490"]}]},options:{indexAxis:"y",plugins:{legend:{display:false}},scales:{x:{beginAtZero:true,ticks:{precision:0}}}}}))}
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
setInterval(loadDashboard,15000);
