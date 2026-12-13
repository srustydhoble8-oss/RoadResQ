
let currentLatitude = null;
let currentLongitude = null;

const form = document.getElementById("incidentForm");
const message = document.getElementById("message");
const incidentList = document.getElementById("incidentList");

// Capture location
document.getElementById("locationBtn").addEventListener("click", () => {

    const locationStatus = document.getElementById("locationStatus");

    if (!navigator.geolocation) {
        locationStatus.textContent = "Location is not supported.";
        return;
    }

    locationStatus.textContent = "Getting location...";

    navigator.geolocation.getCurrentPosition(
        (position) => {
            currentLatitude = position.coords.latitude;
            currentLongitude = position.coords.longitude;

            locationStatus.textContent =
                "Location captured successfully.";
        },
        () => {
            locationStatus.textContent =
                "Location unavailable. You can still submit a report.";
        },
        { timeout: 10000 }
    );
});


// Submit incident
form.addEventListener("submit", async (event) => {

    event.preventDefault();

    const userName = document.getElementById("userName").value.trim();
    const description = document.getElementById("description").value.trim();

    const button = document.getElementById("sosButton");

    button.disabled = true;
    button.textContent = "Submitting...";

    const incident = {
        user_name: userName,
        description: description,
        latitude: currentLatitude,
        longitude: currentLongitude
    };

    try {

        const response = await fetch("/api/incidents", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify(incident)
        });

        const result = await response.json();

        if (!response.ok) {
            throw new Error(result.error || "Submission failed.");
        }

        message.textContent =
            "Report saved! Incident ID: " + result.incident_id +
            ". Status: " + result.status;

        message.style.color = "green";

        form.reset();

        currentLatitude = null;
        currentLongitude = null;

        document.getElementById("locationStatus").textContent =
            "Location not captured yet.";

        loadIncidents();

    } catch (error) {

        message.textContent = error.message;
        message.style.color = "red";

    } finally {

        button.disabled = false;
        button.textContent = "SUBMIT SOS REPORT";

    }
});

// Display saved reports (Day 2 Updated)
async function loadIncidents() {
    try {
        const response = await fetch("/api/incidents");
        if (!response.ok) {
            throw new Error("Could not load reports.");
        }
        const incidents = await response.json();
        incidentList.innerHTML = "";

        if (incidents.length === 0) {
            incidentList.textContent = "No incident reports yet.";
            return;
        }

        incidents.forEach((incident) => {
            const card = document.createElement("div");
            card.className = "incident";

            const heading = document.createElement("h3");
            heading.textContent = "Incident #" + incident.id;

            const name = document.createElement("p");
            name.textContent = "Reported by: " + incident.user_name;

            const description = document.createElement("p");
            description.textContent = "Description: " + incident.description;

            const status = document.createElement("p");
            status.textContent = "Status: " + incident.status;

            // Dropdown menu banayein
            const select = document.createElement("select");
            [
                "Pending Verification",
                "Verified",
                "Response Assigned",
                "Resolved"
            ].forEach((statusOption) => {
                const option = document.createElement("option");
                option.value = statusOption;
                option.textContent = statusOption;
                select.appendChild(option);
            });
            select.value = incident.status;

            // Update Button banayein
            const updateButton = document.createElement("button");
            updateButton.textContent = "Update Status";
            updateButton.addEventListener("click", async () => {
                try {
                    const updateResponse = await fetch(
                        `/api/incidents/${incident.id}/status`,
                        {
                            method: "PATCH",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ status: select.value })
                        }
                    );
                    const result = await updateResponse.json();
                    if (!updateResponse.ok) {
                        throw new Error(result.error);
                    }
                    alert("Status updated successfully!");
                    loadIncidents();
                } catch (error) {
                    alert(error.message);
                }
            });

            card.append(
                heading,
                name,
                description,
                status,
                select,
                updateButton
            );
            incidentList.appendChild(card);
        });
    } catch (error) {
        incidentList.textContent = error.message;
    }
}

document.getElementById("refreshBtn").addEventListener(
    "click",
    loadIncidents
);

loadIncidents();
// --- DAY 3: CRASH SIMULATION & FALSE-ALARM CANCELLATION ---
let countdownTimer = null;

document.getElementById("simulateBtn").addEventListener("click", async () => {
    const acceleration = parseFloat(document.getElementById("accelInput").value);
    const rotation = parseFloat(document.getElementById("rotInput").value);
    const speed_change = parseFloat(document.getElementById("speedInput").value);

    try {
        const response = await fetch("/api/simulate-crash", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ acceleration, rotation, speed_change })
        });
        const result = await response.json();

        if (!response.ok) {
            alert(result.error);
            return;
        }

        if (result.alert) {
            triggerCrashCountdown(result.reason);
        } else {
            alert("✅ Safe: " + result.reason);
        }
    } catch (error) {
        alert("Simulation error: " + error.message);
    }
});

function triggerCrashCountdown(reason) {
    const alertBox = document.getElementById("alertBox");
    const alertReason = document.getElementById("alertReason");
    const countdownSpan = document.getElementById("countdown");

    alertReason.textContent = reason;
    alertBox.style.display = "block";

    let secondsLeft = 10;
    countdownSpan.textContent = secondsLeft;

    clearInterval(countdownTimer);
    countdownTimer = setInterval(async () => {
        secondsLeft--;
        countdownSpan.textContent = secondsLeft;

        if (secondsLeft <= 0) {
            clearInterval(countdownTimer);
            alertBox.style.display = "none";
            await sendAutomaticSOS(reason);
        }
    }, 1000);
}

// False Alarm Cancel Button
document.getElementById("cancelAlertBtn").addEventListener("click", () => {
    clearInterval(countdownTimer);
    document.getElementById("alertBox").style.display = "none";
    alert("False alarm cancelled! No SOS was sent.");
});

// Automatic SOS Report bhejne ka function
async function sendAutomaticSOS(reason) {
    try {
        const response = await fetch("/api/incidents", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                user_name: "Auto-Sensor System",
                description: "AUTOMATIC CRASH ALERT: " + reason,
                latitude: currentLatitude,
                longitude: currentLongitude
            })
        });
        const result = await response.json();
        if (response.ok) {
            alert("🚨 Time up! Automatic SOS Report #" + result.incident_id + " sent to dashboard!");
            loadIncidents();
        }
    } catch (error) {
        alert("Failed to send auto-SOS: " + error.message);
    }
}

