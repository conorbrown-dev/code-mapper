package com.example.thrusters.repo;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import com.example.thrusters.model.Report;

public interface ReportRepository extends JpaRepository<Report, Long> {

	List<Report> findByTitleContaining(String text);

	@Modifying
	@Query("UPDATE Report r SET r.archived = true WHERE r.id = :id")
	int archive(Long id);
}
