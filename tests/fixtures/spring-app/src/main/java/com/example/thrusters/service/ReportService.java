package com.example.thrusters.service;

import java.util.List;
import com.example.thrusters.model.Report;

public interface ReportService {

	List<Report> all();

	Report find(Long id);

	Report add(Report report);

	void archive(Long id);

	int count();
}
