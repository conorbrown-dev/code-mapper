package com.example.thrusters.model;

import jakarta.persistence.Entity;

@Entity
public class Thruster extends BaseEntity {

	private String modelName;

	private double ratedThrust;

	public String getModelName() {
		return modelName;
	}
}
