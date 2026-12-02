using DotnetApp.Models;
using Microsoft.EntityFrameworkCore;

namespace DotnetApp.Data;

/// <summary>The app's connection to the database: one DbSet per table.</summary>
public class AppDbContext(DbContextOptions<AppDbContext> options) : DbContext(options)
{
    public DbSet<Report> Reports => Set<Report>();
    public DbSet<Thruster> Thrusters { get; set; } = null!;

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        modelBuilder.Entity<Thruster>().ToTable("thrusters");
    }
}
