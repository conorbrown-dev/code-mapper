package com.example.thrusters.model;

import java.time.LocalDate;
import jakarta.persistence.*;

/** One test firing of a thruster. */
@Entity
@Table(name = "reports")
public class Report extends BaseEntity {

	@Column(name = "report_title")
	private String title;

	private LocalDate testDate;

	private boolean archived;

	@ManyToOne
	@JoinColumn(name = "thruster_id")
	private Thruster thruster;

	@Transient
	private String scratch;

	public String getTitle() {
		return title;
	}

	public void setTitle(String title) {
		this.title = title;
	}

	public Thruster getThruster() {
		return thruster;
	}

	/**
	 * A short label for lists, such as "W-100 (2024-05-01)".
	 */
	public String label() {
		return title + " (" + testDate + ")";
	}
}
