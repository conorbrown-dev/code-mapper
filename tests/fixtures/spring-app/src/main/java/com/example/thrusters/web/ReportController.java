package com.example.thrusters.web;

import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.ModelAndView;
import com.example.thrusters.model.Report;
import com.example.thrusters.model.Thruster;
import com.example.thrusters.repo.ThrusterRepository;
import com.example.thrusters.service.ReportService;

@Controller
@RequestMapping("/reports")
class ReportController {

	private static final String VIEW_FORM = "reports/form";

	private final ReportService service;

	private final ThrusterRepository thrusters;

	ReportController(ReportService service, ThrusterRepository thrusters) {
		this.service = service;
		this.thrusters = thrusters;
	}

	@ModelAttribute("thrusters")
	public Iterable<Thruster> thrusters() {
		return thrusters.findAll();
	}

	@GetMapping
	public String list(Model model) {
		model.addAttribute("reports", service.all());
		return "reports/list";
	}

	@GetMapping("/{id}")
	public ModelAndView detail(@PathVariable("id") Long id) {
		ModelAndView mav = new ModelAndView("reports/detail");
		mav.addObject("report", service.find(id));
		return mav;
	}

	@GetMapping("/new")
	public String newForm(Model model) {
		model.addAttribute("report", new Report());
		return VIEW_FORM;
	}

	@PostMapping("/new")
	public String create(Report report) {
		Report saved = service.add(report);
		return "redirect:/reports/" + saved.getId();
	}

	@PostMapping("/{id}/archive")
	public String archive(@PathVariable Long id) {
		service.archive(id);
		return "redirect:/reports";
	}
}
