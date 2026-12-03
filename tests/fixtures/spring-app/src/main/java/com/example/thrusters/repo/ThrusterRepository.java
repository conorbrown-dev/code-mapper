package com.example.thrusters.repo;

import org.springframework.data.repository.CrudRepository;
import com.example.thrusters.model.Thruster;

public interface ThrusterRepository extends CrudRepository<Thruster, Long> {
}
