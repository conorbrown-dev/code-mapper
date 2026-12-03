package com.example.thrusters.service;

import java.util.List;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestTemplate;
import com.example.thrusters.model.Report;
import com.example.thrusters.repo.ReportRepository;

@Service
public class ReportServiceImpl implements ReportService {

	private final ReportRepository reports;

	private final JdbcTemplate jdbc;

	private final RestTemplate http = new RestTemplate();

	@Value("${webhooks.deleted}")
	private String webhookUrl;

	public ReportServiceImpl(ReportRepository reports, JdbcTemplate jdbc) {
		this.reports = reports;
		this.jdbc = jdbc;
	}

	@Override
	public List<Report> all() {
		return reports.findAll();
	}

	@Override
	public Report find(Long id) {
		return reports.findById(id).orElseThrow();
	}

	@Override
	public Report add(Report report) {
		report.setTitle(normalize(report.getTitle()));
		return reports.save(report);
	}

	@Override
	public void archive(Long id) {
		this.reports.archive(id);
		http.postForObject(webhookUrl, id, String.class);
	}

	@Override
	public int count() {
		return jdbc.queryForObject("SELECT COUNT(*) FROM reports WHERE archived = false", Integer.class);
	}

	private String normalize(String title) {
		return title == null ? "" : title.trim().toUpperCase();
	}
}
