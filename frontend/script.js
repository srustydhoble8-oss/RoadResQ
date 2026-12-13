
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
