using System.ComponentModel.DataAnnotations.Schema;

namespace DotnetApp.Models;

[Table("reports")]
public class Report
{
    public int Id { get; set; }
    public string Title { get; set; } = "";
    public double PeakThrust { get; set; }
    public int ThrusterId { get; set; }
    public Thruster? Thruster { get; set; }
}

public record ReportSummary(int Id, string Title);
