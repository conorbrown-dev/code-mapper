using Microsoft.AspNetCore.Mvc;
namespace DotnetApp.Controllers;

public class HomeController : Controller
{
    public IActionResult Index() => RedirectToAction("Index", "Reports");
}
