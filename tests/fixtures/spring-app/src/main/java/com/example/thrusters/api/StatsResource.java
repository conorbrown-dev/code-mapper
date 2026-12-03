package com.example.thrusters.api;

import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import com.example.thrusters.service.ReportService;

@Path("/api/stats")
public class StatsResource {

	private final ReportService reports;

	public StatsResource(ReportService reports) {
		this.reports = reports;
	}

	@GET
	public String stats() {
		return "{\"reports\": " + reports.count() + "}";
	}
}
