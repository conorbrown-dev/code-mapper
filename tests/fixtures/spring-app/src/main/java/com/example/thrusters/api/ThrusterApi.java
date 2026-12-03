package com.example.thrusters.api;

import org.springframework.web.bind.annotation.*;
import com.example.thrusters.model.Thruster;
import com.example.thrusters.repo.ThrusterRepository;

@RestController
@RequestMapping("/api/thrusters")
public class ThrusterApi {

	private final ThrusterRepository thrusters;

	public ThrusterApi(ThrusterRepository thrusters) {
		this.thrusters = thrusters;
	}

	@GetMapping
	public Iterable<Thruster> all() {
		return thrusters.findAll();
	}

	@GetMapping("/{id:\\d+}")
	public Thruster one(@PathVariable Long id) {
		return thrusters.findById(id).orElseThrow();
	}

	@DeleteMapping(path = "/{id}")
	public void delete(@PathVariable Long id) {
		thrusters.deleteById(id);
		System.out.println(System.getenv("AUDIT_CHANNEL"));
	}
}
